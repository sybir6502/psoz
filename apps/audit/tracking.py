"""Automatyczne zapisywanie zmian wybranych modeli w dzienniku zdarzeń."""

import datetime
import decimal
import uuid

from django.apps import apps
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.contrib.contenttypes.models import ContentType
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_save

from .middleware import client_ip, current_request
from .models import AuditEvent

TRACKED_MODELS = [
    "accounts.User",
    "accounts.Company",
    "accounts.DirectoryGroup",
    "access.Role",
    "access.RoleAssignment",
    "catalog.ObjectType",
    "catalog.AttributeDefinition",
    "catalog.Asset",
    "tickets.TicketType",
    "tickets.Workflow",
    "tickets.State",
    "tickets.Transition",
    "ideas.Idea",
    "paperless.DocumentLink",
]
# Pól technicznych lub wrażliwych nie zapisujemy.
IGNORED_FIELDS = {"password", "last_login", "updated_at", "created_at", "path", "depth", "last_directory_sync"}


def _jsonable(value):
    if isinstance(value, (datetime.date, datetime.datetime, uuid.UUID, decimal.Decimal)):
        return str(value)
    return value


def _snapshot(instance):
    data = {}
    for field in instance._meta.concrete_fields:
        if field.name in IGNORED_FIELDS:
            continue
        data[field.attname] = _jsonable(getattr(instance, field.attname))
    return data


def record(action, instance=None, changes=None, actor=None, request=None, repr_text=None):
    request = request if request is not None else current_request()
    if actor is None and request is not None:
        user = getattr(request, "user", None)
        actor = user if getattr(user, "is_authenticated", False) else None
    event = AuditEvent(
        action=action,
        actor=actor if actor is not None and actor.pk else None,
        actor_name=actor.get_username() if actor is not None else "",
        changes=changes or {},
        ip_address=client_ip(request),
    )
    if instance is not None:
        event.content_type = ContentType.objects.get_for_model(instance, for_concrete_model=False)
        event.object_id = str(instance.pk)
        event.object_repr = (repr_text or str(instance))[:300]
    elif repr_text:
        event.object_repr = repr_text[:300]
    event.save()
    return event


def _pre_save(sender, instance, raw=False, **kwargs):
    if raw or instance._state.adding or instance.pk is None:
        instance._audit_before = None
        return
    old = sender._default_manager.filter(pk=instance.pk).first()
    instance._audit_before = _snapshot(old) if old is not None else None


def _post_save(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    after = _snapshot(instance)
    before = getattr(instance, "_audit_before", None)
    if created or before is None:
        record(AuditEvent.Action.CREATE, instance, {k: [None, v] for k, v in after.items() if v not in (None, "", [], {})})
        return
    diff = {k: [before.get(k), v] for k, v in after.items() if before.get(k) != v}
    if diff:
        record(AuditEvent.Action.UPDATE, instance, diff)


def _post_delete(sender, instance, **kwargs):
    record(AuditEvent.Action.DELETE, instance, {k: [v, None] for k, v in _snapshot(instance).items()})


def _m2m_changed(sender, instance, action, pk_set, model, **kwargs):
    if action not in {"post_add", "post_remove", "post_clear"}:
        return
    field = next(
        (f.name for f in instance._meta.many_to_many if f.remote_field.through is sender),
        sender.__name__,
    )
    change = {"post_add": "dodano", "post_remove": "usunięto", "post_clear": "wyczyszczono"}[action]
    record(AuditEvent.Action.UPDATE, instance, {field: {change: sorted(str(pk) for pk in (pk_set or []))}})


def _logged_in(sender, request, user, **kwargs):
    record(AuditEvent.Action.LOGIN, user, actor=user, request=request)


def _logged_out(sender, request, user, **kwargs):
    if user is not None:
        record(AuditEvent.Action.LOGOUT, user, actor=user, request=request)


def _login_failed(sender, credentials, request=None, **kwargs):
    username = str(credentials.get("username", ""))[:150]
    record(AuditEvent.Action.LOGIN_FAILED, request=request, repr_text=f"login: {username}")


def connect():
    for label in TRACKED_MODELS:
        model = apps.get_model(label)
        uid = f"psoz-audit-{label}"
        pre_save.connect(_pre_save, sender=model, dispatch_uid=f"{uid}-pre")
        post_save.connect(_post_save, sender=model, dispatch_uid=f"{uid}-post")
        post_delete.connect(_post_delete, sender=model, dispatch_uid=f"{uid}-del")
        for field in model._meta.many_to_many:
            m2m_changed.connect(_m2m_changed, sender=field.remote_field.through, dispatch_uid=f"{uid}-m2m-{field.name}")
    user_logged_in.connect(_logged_in, dispatch_uid="psoz-audit-login")
    user_logged_out.connect(_logged_out, dispatch_uid="psoz-audit-logout")
    user_login_failed.connect(_login_failed, dispatch_uid="psoz-audit-login-failed")
