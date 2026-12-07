from django import forms
from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET, require_POST

from apps.activity import registry

from . import services
from .models import Member

PAGE = 50


class MessageForm(forms.Form):
    body = forms.CharField(
        label="Wiadomość",
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Napisz wiadomość… (@login – powiadom osobę)"}),
    )
    is_internal = forms.BooleanField(label="Wewnętrzna", required=False)


def chat_context(request, entity):
    """Dane do panelu rozmowy (szablon chat/panel.html)."""
    if not services.enabled_for(entity):
        return {}
    kind = registry.kind_of(entity)
    visible = services.visible_messages(request.user, entity)
    latest = list(visible.order_by("-pk")[:PAGE])[::-1]
    last_id = latest[-1].pk if latest else 0
    if last_id:
        services.mark_read(request.user, entity, last_id)
    member = Member.objects.for_entity(entity).filter(user=request.user).first()
    return {
        "chat_kind": kind.name,
        "chat_id": entity.pk,
        "chat_messages": latest,
        "chat_more": visible.count() > len(latest),
        "chat_last_id": last_id,
        "chat_form": MessageForm(auto_id="chat_%s"),
        "chat_internal": kind.can_see_internal(request.user, entity),
        "chat_member": member,
    }


def _resolve(request, kind, object_id):
    if kind not in services.CHAT_KINDS:
        raise Http404
    return registry.resolve(request.user, kind, object_id)


def _since(request, entity, after):
    new = list(services.visible_messages(request.user, entity).filter(pk__gt=after)[:PAGE])
    last_id = new[-1].pk if new else after
    if new:
        services.mark_read(request.user, entity, last_id)
    html = render_to_string("chat/messages.html", {"chat_messages": new, "user": request.user})
    return JsonResponse({"html": html, "last_id": last_id, "count": len(new)})


@login_required
@require_GET
def poll(request, kind, object_id):
    _kind, entity = _resolve(request, kind, object_id)
    try:
        after = int(request.GET.get("po", 0))
    except ValueError:
        after = 0
    return _since(request, entity, after)


def _wants_json(request):
    return request.headers.get("X-Requested-With") == "fetch"


@login_required
@require_POST
def send(request, kind, object_id):
    kind_obj, entity = _resolve(request, kind, object_id)
    form = MessageForm(request.POST)
    if not form.is_valid():
        if _wants_json(request):
            return JsonResponse({"error": "Wiadomość jest pusta albo za długa."}, status=400)
        flash.error(request, "Wiadomość jest pusta albo za długa.")
        return redirect(entity.get_absolute_url() + "#rozmowa")
    internal = form.cleaned_data["is_internal"]
    if internal and not kind_obj.can_see_internal(request.user, entity):
        raise PermissionDenied
    services.post(request.user, entity, form.cleaned_data["body"], internal=internal)
    if _wants_json(request):
        try:
            after = int(request.POST.get("po", 0))
        except ValueError:
            after = 0
        return _since(request, entity, after)
    return redirect(entity.get_absolute_url() + "#rozmowa")


@login_required
def inbox(request):
    return render(request, "chat/inbox.html", {"conversations": services.unread(request.user)})


@login_required
@require_POST
def toggle_mute(request, kind, object_id):
    _kind, entity = _resolve(request, kind, object_id)
    member = services.join(request.user, entity)
    member.muted = not member.muted
    member.save(update_fields=["muted"])
    flash.success(request, "Rozmowa wyciszona." if member.muted else "Obserwujesz rozmowę.")
    return redirect(entity.get_absolute_url() + "#rozmowa")
