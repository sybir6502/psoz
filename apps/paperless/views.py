from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.activity import registry
from apps.activity.models import Attachment

from . import services
from .client import PaperlessError, get_client, is_configured
from .models import DocumentLink


def documents_context(request, entity):
    """Dane do panelu dokumentów (szablon paperless/panel.html)."""
    if not services.enabled_for(entity):
        return {}
    kind = registry.kind_of(entity)
    can_link = services.can_link(request.user, entity)
    return {
        "documents_kind": kind.name,
        "documents_id": entity.pk,
        "documents": services.visible_links(request.user, entity),
        "documents_can_link": can_link,
        "documents_can_send": can_link,
        "documents_open_in_paperless": not request.user.is_external,
    }


def _entity(request, kind, object_id):
    if kind not in services.KINDS:
        raise Http404
    kind_obj, entity = registry.resolve(request.user, kind, object_id)
    if not services.can_link(request.user, entity):
        raise PermissionDenied
    return kind_obj, entity


@login_required
def search(request, kind, object_id):
    kind_obj, entity = _entity(request, kind, object_id)
    query = request.GET.get("q", "").strip()[:200]
    results, error = [], None
    try:
        results = get_client().search(query)
    except PaperlessError as exc:
        error = str(exc)
    linked = set(DocumentLink.objects.for_entity(entity).values_list("document_id", flat=True))
    return render(
        request,
        "paperless/search.html",
        {
            "entity": entity,
            "kind": kind_obj.name,
            "query": query,
            "results": results,
            "error": error,
            "linked": linked,
            "can_internal": kind_obj.can_see_internal(request.user, entity),
        },
    )


class LinkForm(forms.Form):
    document_id = forms.IntegerField(min_value=1)
    is_internal = forms.BooleanField(required=False)


@login_required
@require_POST
def link(request, kind, object_id):
    kind_obj, entity = _entity(request, kind, object_id)
    form = LinkForm(request.POST)
    if not form.is_valid():
        raise Http404
    internal = form.cleaned_data["is_internal"]
    if internal and not kind_obj.can_see_internal(request.user, entity):
        raise PermissionDenied
    try:
        record = services.link(request.user, entity, form.cleaned_data["document_id"], internal=internal)
    except PaperlessError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Podpięto dokument „{record.title}”.")
    return redirect(entity.get_absolute_url() + "#dokumenty")


@login_required
@require_POST
def unlink(request, pk):
    record = get_object_or_404(DocumentLink, pk=pk)
    entity = record.entity
    if entity is None or not services.can_link(request.user, entity) or not services.can_open(request.user, record):
        raise PermissionDenied
    record.delete()
    messages.success(request, f"Odpięto dokument „{record.title}” (w Paperless pozostaje bez zmian).")
    return redirect(entity.get_absolute_url() + "#dokumenty")


@login_required
@require_POST
def send_attachment(request, pk):
    attachment = get_object_or_404(Attachment, pk=pk)
    entity = attachment.entity
    if entity is None or not services.enabled_for(entity):
        raise Http404
    kind = registry.kind_of(entity)
    if not services.can_link(request.user, entity):
        raise PermissionDenied
    if attachment.is_internal and not kind.can_see_internal(request.user, entity):
        raise PermissionDenied
    if attachment.paperless_links.exclude(status=DocumentLink.Status.FAILED).exists():
        messages.warning(request, "Ten załącznik już wysłano do Paperless.")
    else:
        services.send_attachment(request.user, attachment)
        messages.success(
            request, f"Plik „{attachment.original_name}” zostanie wysłany do Paperless; po przetworzeniu pojawi się w dokumentach."
        )
    return redirect(entity.get_absolute_url() + "#dokumenty")


@login_required
def open_file(request, pk, variant):
    """Podgląd lub miniatura dokumentu przez PSOZ (z kontrolą uprawnień w PSOZ)."""
    record = get_object_or_404(DocumentLink, pk=pk, status=DocumentLink.Status.LINKED)
    if not is_configured() or not services.can_open(request.user, record):
        raise PermissionDenied
    try:
        upstream = get_client().file(record.document_id, variant)
    except PaperlessError as exc:
        if variant == "thumb":
            raise Http404 from exc
        messages.error(request, str(exc))
        return redirect(record.entity.get_absolute_url() + "#dokumenty")
    content_type = upstream.headers.get("Content-Type", "application/octet-stream")
    allowed = {"application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif"}
    inline = content_type.split(";")[0].strip() in allowed

    def stream():
        try:
            while chunk := upstream.read(64 * 1024):
                yield chunk
        finally:
            upstream.close()

    response = StreamingHttpResponse(stream(), content_type=content_type if inline else "application/octet-stream")
    if variant != "thumb":
        disposition = upstream.headers.get("Content-Disposition") or ""
        if not inline and disposition:
            response["Content-Disposition"] = disposition.replace("inline", "attachment")
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
    response["Cache-Control"] = "private, max-age=300"
    return response
