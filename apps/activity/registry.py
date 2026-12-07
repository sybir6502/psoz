"""Które byty mogą mieć komentarze i załączniki, i kto ma do nich dostęp.

Do adresów URL trafia tylko nazwa z rejestru ("asset", "ticket"), nie dowolny model,
więc nie da się w ten sposób dobrać do bytu spoza listy.
"""

from dataclasses import dataclass
from typing import Callable

from django.core.exceptions import PermissionDenied
from django.http import Http404

from apps.access import permissions as perms
from apps.access import services as access


@dataclass(frozen=True)
class EntityKind:
    name: str
    model_label: str
    can_view: Callable
    can_see_internal: Callable

    @property
    def model(self):
        from django.apps import apps

        return apps.get_model(self.model_label)


def _asset_view(user, asset):
    return access.has_perm(user, perms.ASSET_VIEW, asset)


def _asset_internal(user, asset):
    return not user.is_external and access.has_perm(user, perms.INTERNAL_VIEW, asset)


def _ticket_view(user, ticket):
    from apps.tickets.services import can_view

    return can_view(user, ticket)


def _ticket_internal(user, ticket):
    from apps.tickets.services import can_see_internal

    return can_see_internal(user, ticket)


def _idea_view(user, idea):
    from apps.ideas.access import can_view

    return can_view(user, idea)


def _idea_internal(user, idea):
    from apps.ideas.access import can_manage

    return can_manage(user)


KINDS = {
    "asset": EntityKind("asset", "catalog.Asset", _asset_view, _asset_internal),
    "ticket": EntityKind("ticket", "tickets.Ticket", _ticket_view, _ticket_internal),
    "idea": EntityKind("idea", "ideas.Idea", _idea_view, _idea_internal),
}


def kind_of(entity):
    label = entity._meta.label
    for kind in KINDS.values():
        if kind.model_label == label:
            return kind
    raise KeyError(label)


def resolve(user, kind_name, object_id):
    """Zwraca (rodzaj, byt) albo 404/403."""
    kind = KINDS.get(kind_name)
    if kind is None:
        raise Http404
    try:
        entity = kind.model.objects.get(pk=object_id)
    except (kind.model.DoesNotExist, ValueError):
        raise Http404
    if not kind.can_view(user, entity):
        raise PermissionDenied
    return kind, entity
