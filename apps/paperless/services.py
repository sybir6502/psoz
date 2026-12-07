import datetime

from django.conf import settings
from django.db import IntegrityError, transaction

from apps.access import permissions as perms
from apps.access import services as access
from apps.activity import registry

from . import client as paperless
from .models import DocumentLink

KINDS = {"asset", "ticket"}


def enabled_for(entity):
    if not paperless.is_configured():
        return False
    try:
        return registry.kind_of(entity).name in KINDS
    except KeyError:
        return False


def _asset_of(entity):
    return entity.asset if registry.kind_of(entity).name == "ticket" else entity


def can_link(user, entity):
    """Wyszukiwanie w Paperless i podpinanie: rola z uprawnieniem documents.link na obiekcie.
    Firmy zewnętrzne nigdy (wyszukiwarka pokazuje całe archiwum widoczne dla konta PSOZ)."""
    if not enabled_for(entity) or user.is_external:
        return False
    return registry.kind_of(entity).can_view(user, entity) and access.has_perm(
        user, perms.DOCUMENTS_LINK, _asset_of(entity)
    )


def visible_links(user, entity):
    kind = registry.kind_of(entity)
    links = DocumentLink.objects.for_entity(entity).select_related("added_by")
    if not kind.can_see_internal(user, entity):
        links = links.filter(is_internal=False)
    return links


def can_open(user, link):
    entity = link.entity
    if entity is None:
        return False
    kind = registry.kind_of(entity)
    if not kind.can_view(user, entity):
        return False
    return not link.is_internal or kind.can_see_internal(user, entity)


def _date(value):
    try:
        return datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None


def link(user, entity, document_id, internal=False):
    """Podpina istniejący dokument; tytuł i datę pobiera z Paperless (sprawdza, że istnieje)."""
    doc = paperless.get_client().document(document_id)
    try:
        with transaction.atomic():
            return DocumentLink.objects.create(
                entity=entity,
                document_id=doc["id"],
                title=doc["title"][:300],
                document_date=_date(doc["created"]),
                is_internal=internal,
                added_by=user,
            )
    except IntegrityError:
        raise paperless.PaperlessError("Ten dokument jest już podpięty.") from None


def send_attachment(user, attachment):
    """Zleca wysłanie załącznika PSOZ do Paperless (robi to worker)."""
    from apps.automation.jobs import enqueue

    entity = attachment.entity
    record = DocumentLink.objects.create(
        entity=entity,
        title=(attachment.description or attachment.original_name)[:300],
        status=DocumentLink.Status.PENDING,
        attachment=attachment,
        is_internal=attachment.is_internal,
        added_by=user,
    )
    enqueue("paperless_upload", {"link_id": record.pk})  # zadanie zapisuje się w tej samej transakcji
    return record


def tags():
    return [int(t) for t in settings.PSOZ_PAPERLESS_TAGS if str(t).strip().isdigit()]
