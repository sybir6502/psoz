import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import Count, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.template.loader import render_to_string
from django.utils import timezone

from apps.activity import registry

from .models import Member, Message

CHAT_KINDS = {"asset", "ticket"}
MENTION_RE = re.compile(r"(?<![\w.@])@([\w.\-]+)")


def enabled_for(entity):
    try:
        return registry.kind_of(entity).name in CHAT_KINDS
    except KeyError:
        return False


def _ct(entity):
    return ContentType.objects.get_for_model(entity, for_concrete_model=False)


def visible_messages(user, entity):
    kind = registry.kind_of(entity)
    messages = Message.objects.for_entity(entity).select_related("author")
    if not kind.can_see_internal(user, entity):
        messages = messages.filter(is_internal=False)
    return messages


def join(user, entity, read_up_to=None):
    member, _ = Member.objects.get_or_create(user=user, content_type=_ct(entity), object_id=str(entity.pk))
    if read_up_to is not None and read_up_to > member.last_read_id:
        member.last_read_id = read_up_to
        member.save(update_fields=["last_read_id"])
    return member


def mark_read(user, entity, up_to):
    """Oznacza jako przeczytane, ale tylko gdy użytkownik już uczestniczy w rozmowie
    (samo otwarcie strony obiektu nikogo nie zapisuje do rozmowy)."""
    Member.objects.for_entity(entity).filter(user=user, last_read_id__lt=up_to).update(last_read_id=up_to)


def _parties(entity):
    """Osoby z założenia zainteresowane rozmową: strony zgłoszenia."""
    if registry.kind_of(entity).name != "ticket":
        return []
    return [u for u in (entity.reporter, entity.assignee) if u is not None]


def _mentioned(body, entity, internal):
    kind = registry.kind_of(entity)
    names = {m.rstrip(".-") for m in MENTION_RE.findall(body)}
    if not names:
        return []
    users = get_user_model().objects.filter(is_active=True)
    query = Q()
    for name in names:
        query |= Q(username__iexact=name)
    result = []
    for user in users.filter(query):
        if not kind.can_view(user, entity):
            continue  # nie wciągamy do rozmowy kogoś, kto jej nie zobaczy
        if internal and not kind.can_see_internal(user, entity):
            continue
        result.append(user)
    return result


@transaction.atomic
def post(user, entity, body, internal=False):
    kind = registry.kind_of(entity)
    message = Message.objects.create(entity=entity, author=user, body=body.strip(), is_internal=internal)
    join(user, entity, read_up_to=message.pk)
    mentioned = [u for u in _mentioned(body, entity, internal) if u.pk != user.pk]
    if mentioned:
        message.mentions.set(mentioned)
    for other in [*mentioned, *_parties(entity)]:
        if other.pk != user.pk and kind.can_view(other, entity):
            join(other, entity)
    if kind.name == "ticket":
        type(entity).objects.filter(pk=entity.pk).update(last_activity_at=timezone.now())
    _notify_mentions(message, mentioned)  # e-maile idą przez kolejkę zapisaną w tej samej transakcji
    return message


def _notify_mentions(message, users):
    from apps.notifications.services import queue_email

    entity = message.entity
    url = settings.PSOZ_BASE_URL.rstrip("/") + entity.get_absolute_url() + "#rozmowa"
    for user in users:
        if not user.email:
            continue
        body = render_to_string(
            "chat/mention_email.txt", {"message": message, "entity": entity, "url": url, "user": user}
        )
        queue_email(user.email, f"{message.author.get_full_name() or message.author.username} wspomina Cię: {entity}", body)


def unread(user, only_unread=False):
    """Rozmowy użytkownika z liczbą nieprzeczytanych wiadomości (od innych osób),
    najpierw te z nieprzeczytanymi. Uwzględnia aktualne uprawnienia."""
    def count(internal_too):
        messages = Message.objects.filter(
            content_type=OuterRef("content_type"), object_id=OuterRef("object_id"), pk__gt=OuterRef("last_read_id")
        ).exclude(author=user)
        if not internal_too:
            messages = messages.filter(is_internal=False)
        counted = messages.order_by().values("content_type").annotate(n=Count("pk")).values("n")
        return Coalesce(Subquery(counted, output_field=IntegerField()), 0)

    last = Message.objects.filter(content_type=OuterRef("content_type"), object_id=OuterRef("object_id"))
    members = (
        Member.objects.filter(user=user)
        .select_related("content_type")
        .annotate(
            unread_all=count(True),
            unread_public=count(False),
            last_id=Subquery(last.order_by("-pk").values("pk")[:1]),
        )
    )
    if only_unread:
        members = members.filter(unread_all__gt=0, muted=False)
    result = []
    for member in members:
        entity = member.entity
        if entity is None:
            continue
        try:
            kind = registry.kind_of(entity)
        except KeyError:
            continue
        if not kind.can_view(user, entity):
            continue
        n = member.unread_all
        if member.unread_all != member.unread_public and not kind.can_see_internal(user, entity):
            n = member.unread_public
        member.unread_count = 0 if member.muted else n
        member.entity_obj = entity
        member.kind_name = kind.name
        result.append(member)
    result.sort(key=lambda m: (m.unread_count == 0, -(m.last_id or 0)))
    return result


def unread_total(user):
    return sum(m.unread_count for m in unread(user, only_unread=True))
