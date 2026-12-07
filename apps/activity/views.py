import mimetypes

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from . import registry
from .models import Attachment, Comment


class CommentForm(forms.Form):
    body = forms.CharField(label="Komentarz", widget=forms.Textarea(attrs={"rows": 3}), max_length=10000)
    is_internal = forms.BooleanField(label="Wewnętrzny (niewidoczny dla firm zewnętrznych)", required=False)


class AttachmentForm(forms.Form):
    file = forms.FileField(label="Plik")
    description = forms.CharField(label="Opis", max_length=300, required=False)
    is_internal = forms.BooleanField(label="Wewnętrzny", required=False)

    def clean_file(self):
        upload = self.cleaned_data["file"]
        limit = settings.PSOZ_MAX_UPLOAD_MB * 1024 * 1024
        if upload.size > limit:
            raise forms.ValidationError(f"Plik jest za duży (limit {settings.PSOZ_MAX_UPLOAD_MB} MB).")
        return upload


def activity_context(request, entity):
    """Dane do panelu komentarzy i załączników (szablon activity/panel.html)."""
    kind = registry.kind_of(entity)
    internal = kind.can_see_internal(request.user, entity)
    comments = Comment.objects.for_entity(entity).select_related("author")
    attachments = Attachment.objects.for_entity(entity).select_related("uploaded_by")
    if not internal:
        comments = comments.filter(is_internal=False)
        attachments = attachments.filter(is_internal=False)
    from apps.chat.views import chat_context
    from apps.paperless.views import documents_context

    return {
        **chat_context(request, entity),
        **documents_context(request, entity),
        "activity_kind": kind.name,
        "activity_id": entity.pk,
        "comments": comments,
        "attachments": attachments,
        "can_post_internal": internal,
        "comment_form": CommentForm(),
        "attachment_form": AttachmentForm(),
    }


def _back(entity):
    return redirect(entity.get_absolute_url())


@login_required
@require_POST
def add_comment(request, kind, object_id):
    kind_obj, entity = registry.resolve(request.user, kind, object_id)
    form = CommentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Komentarz jest pusty albo za długi.")
        return _back(entity)
    internal = form.cleaned_data["is_internal"]
    if internal and not kind_obj.can_see_internal(request.user, entity):
        raise PermissionDenied
    comment = Comment.objects.create(
        entity=entity, author=request.user, body=form.cleaned_data["body"].strip(), is_internal=internal
    )
    if kind_obj.name == "ticket":
        from apps.tickets.services import comment_added

        comment_added(request.user, entity, comment)
    return _back(entity)


@login_required
@require_POST
def add_attachment(request, kind, object_id):
    kind_obj, entity = registry.resolve(request.user, kind, object_id)
    form = AttachmentForm(request.POST, request.FILES)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return _back(entity)
    internal = form.cleaned_data["is_internal"]
    if internal and not kind_obj.can_see_internal(request.user, entity):
        raise PermissionDenied
    upload = form.cleaned_data["file"]
    Attachment.objects.create(
        entity=entity,
        file=upload,
        original_name=upload.name[:255],
        size=upload.size,
        mime_type=(upload.content_type or "")[:100],
        description=form.cleaned_data["description"],
        is_internal=internal,
        uploaded_by=request.user,
    )
    messages.success(request, f"Dodano załącznik „{upload.name}”.")
    return _back(entity)


@login_required
def download_attachment(request, pk):
    attachment = get_object_or_404(Attachment, pk=pk)
    kind = registry.kind_of(attachment.entity) if attachment.entity is not None else None
    if kind is None:
        raise Http404
    if not kind.can_view(request.user, attachment.entity):
        raise PermissionDenied
    if attachment.is_internal and not kind.can_see_internal(request.user, attachment.entity):
        raise PermissionDenied
    content_type = mimetypes.guess_type(attachment.original_name)[0] or "application/octet-stream"
    inline = content_type in {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp"}
    response = FileResponse(
        attachment.file.open("rb"),
        as_attachment=not inline,
        filename=attachment.original_name,
        content_type=content_type,
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
    return response
