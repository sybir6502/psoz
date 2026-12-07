"""Logika zgłoszeń: widoczność, tworzenie, przejścia, przypisania, wersje workflow."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.access import permissions as perms
from apps.access import services as access

from .models import State, Ticket, TicketCounter, TicketEvent, TicketType, Transition, Workflow

# --- widoczność i uprawnienia --------------------------------------------------------------


def tickets_for(user):
    """Zgłoszenia widoczne dla użytkownika.

    Widzi je ten, kto ma ticket.view na obiekcie zgłoszenia, oraz zawsze: zgłaszający,
    osoba przypisana i użytkownicy przypisanej firmy zewnętrznej.
    """
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return Ticket.objects.none()
    if user.is_superuser:
        return Ticket.objects.all()
    condition = Q(asset__in=access.assets_for(user, perms.TICKET_VIEW)) | Q(reporter=user) | Q(assignee=user)
    if user.company_id:
        condition |= Q(assignee_company_id=user.company_id)
    return Ticket.objects.filter(condition).distinct()


def is_assigned(user, ticket):
    return ticket.assignee_id == user.pk or (user.company_id and ticket.assignee_company_id == user.company_id)


def can_view(user, ticket):
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    return (
        access.has_perm(user, perms.TICKET_VIEW, ticket.asset)
        or ticket.reporter_id == user.pk
        or bool(is_assigned(user, ticket))
    )


def can_handle(user, ticket):
    """Obsługa: rola z ticket.handle na obiekcie albo przypisanie do zgłoszenia."""
    return access.has_perm(user, perms.TICKET_HANDLE, ticket.asset) or bool(is_assigned(user, ticket))


def can_see_internal(user, ticket):
    return not user.is_external and access.has_perm(user, perms.INTERNAL_VIEW, ticket.asset)


def can_use_transition(user, ticket, transition):
    if transition.from_state_id != ticket.state_id:
        return False
    if transition.allow_reporter and ticket.reporter_id == user.pk:
        return True
    if transition.permission == perms.TICKET_HANDLE:
        return can_handle(user, ticket)
    return access.has_perm(user, transition.permission, ticket.asset)


def available_transitions(user, ticket):
    transitions = Transition.objects.filter(from_state=ticket.state).select_related("to_state")
    return [t for t in transitions if can_use_transition(user, ticket, t)]


def ticket_types_for(asset):
    types = TicketType.objects.filter(is_active=True).prefetch_related("object_types")
    allowed = [t.pk for t in types if not t.object_types.all() or asset.object_type in t.object_types.all()]
    return TicketType.objects.filter(pk__in=allowed)


# --- operacje ------------------------------------------------------------------------------


def _next_number():
    year = timezone.localdate().year
    counter, _ = TicketCounter.objects.select_for_update().get_or_create(year=year)
    counter.value += 1
    counter.save(update_fields=["value"])
    return f"{year}-{counter.value:05d}"


@transaction.atomic
def create_ticket(
    user, *, ticket_type, asset, title, description="", priority=Ticket.Priority.NORMAL, due_date=None, system=False
):
    """Tworzy zgłoszenie. `system=True`: tworzy je reguła automatyczna (bez sprawdzania uprawnień)."""
    if not system and not access.has_perm(user, perms.TICKET_CREATE, asset):
        raise PermissionDenied
    if not ticket_types_for(asset).filter(pk=ticket_type.pk).exists():
        raise ValidationError("Tego typu zgłoszenia nie można utworzyć dla tego obiektu.")
    workflow = ticket_type.current_workflow()
    if workflow is None or workflow.initial_state is None:
        raise ValidationError(f"Typ „{ticket_type}” nie ma opublikowanego workflow.")
    ticket = Ticket.objects.create(
        number=_next_number(),
        ticket_type=ticket_type,
        workflow=workflow,
        state=workflow.initial_state,
        title=title,
        description=description,
        asset=asset,
        priority=priority,
        reporter=user,
        due_date=due_date,
    )
    TicketEvent.objects.create(ticket=ticket, kind=TicketEvent.Kind.CREATED, actor=user, to_state=ticket.state)
    _notify(ticket, "created", user)
    return ticket


@transaction.atomic
def perform_transition(user, ticket, transition, comment="", comment_internal=False, system=False):
    """Zmiana stanu. `system=True`: wykonuje ją reguła automatyczna (bez sprawdzania uprawnień
    i wymagań przejścia, ale nadal tylko z właściwego stanu)."""
    ticket = Ticket.objects.select_for_update().select_related("state", "asset").get(pk=ticket.pk)
    if transition.from_state_id != ticket.state_id:
        raise ValidationError("Zgłoszenie jest w innym stanie niż początek tego przejścia.")
    if not system:
        if not can_use_transition(user, ticket, transition):
            raise PermissionDenied
        if transition.require_comment and not comment.strip():
            raise ValidationError("To przejście wymaga komentarza.")
        if transition.require_assignee and not (ticket.assignee_id or ticket.assignee_company_id):
            raise ValidationError("Najpierw przypisz zgłoszenie do osoby lub firmy.")
        if comment_internal and not can_see_internal(user, ticket):
            raise PermissionDenied

    from_state = ticket.state
    now = timezone.now()
    ticket.state = transition.to_state
    ticket.state_changed_at = now
    ticket.closed_at = now if transition.to_state.is_closed else None
    ticket.last_activity_at = now
    ticket.save(update_fields=["state", "state_changed_at", "closed_at", "last_activity_at", "updated_at"])

    comment_obj = None
    if comment.strip():
        from apps.activity.models import Comment

        comment_obj = Comment.objects.create(
            entity=ticket, author=user, body=comment.strip(), is_internal=comment_internal
        )
    TicketEvent.objects.create(
        ticket=ticket,
        kind=TicketEvent.Kind.TRANSITION,
        actor=user,
        from_state=from_state,
        to_state=transition.to_state,
        transition_name=transition.name,
        data={"comment_id": comment_obj.pk} if comment_obj else {},
    )
    _notify(ticket, "transition", user, transition=transition, comment=comment_obj)
    return ticket


@transaction.atomic
def assign(user, ticket, assignee=None, company=None, system=False):
    if not system and not access.has_perm(user, perms.TICKET_HANDLE, ticket.asset):
        raise PermissionDenied
    if assignee is not None and not assignee.is_active:
        raise ValidationError("Nie można przypisać nieaktywnego użytkownika.")
    if assignee is not None and assignee.company_id and company is not None and assignee.company_id != company.pk:
        raise ValidationError("Osoba z firmy zewnętrznej musi należeć do wskazanej firmy.")
    if (ticket.assignee_id, ticket.assignee_company_id) == (getattr(assignee, "pk", None), getattr(company, "pk", None)):
        return ticket
    ticket.assignee = assignee
    ticket.assignee_company = company
    ticket.last_activity_at = timezone.now()
    ticket.save(update_fields=["assignee", "assignee_company", "last_activity_at", "updated_at"])
    TicketEvent.objects.create(
        ticket=ticket,
        kind=TicketEvent.Kind.ASSIGNED,
        actor=user,
        data={"assignee": str(assignee) if assignee else "", "company": str(company) if company else ""},
    )
    _notify(ticket, "assigned", user)
    return ticket


def record_edit(user, ticket, changed_fields):
    if changed_fields:
        TicketEvent.objects.create(
            ticket=ticket, kind=TicketEvent.Kind.EDITED, actor=user, data={"fields": list(changed_fields)}
        )
        Ticket.objects.filter(pk=ticket.pk).update(last_activity_at=timezone.now())


def comment_added(user, ticket, comment):
    """Wywoływane po dodaniu komentarza do zgłoszenia."""
    Ticket.objects.filter(pk=ticket.pk).update(last_activity_at=timezone.now())
    _notify(ticket, "comment", user, comment=comment)


EVENT_NAMES = {
    "created": "ticket.created",
    "transition": "ticket.transition",
    "assigned": "ticket.assigned",
    "comment": "ticket.commented",
}


def _notify(ticket, event, actor, **extra):
    from apps.automation.events import emit
    from apps.notifications.services import notify_ticket

    notify_ticket(ticket, event, actor, **extra)
    emit(EVENT_NAMES[event], ticket)


# --- wersje workflow -----------------------------------------------------------------------


def validate_workflow(workflow):
    """Zwraca listę problemów; pusta lista = workflow można opublikować."""
    problems = []
    states = list(workflow.states.all())
    transitions = list(workflow.transitions.select_related("from_state", "to_state"))
    initial = [s for s in states if s.is_initial]
    if len(initial) != 1:
        problems.append("Workflow musi mieć dokładnie jeden stan początkowy.")
    if not any(s.is_closed for s in states):
        problems.append("Workflow musi mieć co najmniej jeden stan z kategorii „zamknięte”.")
    if any(t.from_state.workflow_id != workflow.pk or t.to_state.workflow_id != workflow.pk for t in transitions):
        problems.append("Przejścia mogą łączyć tylko stany tego workflow.")
    if len(initial) == 1:
        if initial[0].is_closed:
            problems.append("Stan początkowy nie może być zamknięty.")
        reachable = {initial[0].pk}
        frontier = [initial[0].pk]
        while frontier:
            current = frontier.pop()
            for t in transitions:
                if t.from_state_id == current and t.to_state_id not in reachable:
                    reachable.add(t.to_state_id)
                    frontier.append(t.to_state_id)
        unreachable = [s.name for s in states if s.pk not in reachable]
        if unreachable:
            problems.append("Do tych stanów nie da się dojść ze stanu początkowego: " + ", ".join(unreachable) + ".")
    dead_ends = [s.name for s in states if not s.is_closed and not any(t.from_state_id == s.pk for t in transitions)]
    if dead_ends:
        problems.append("Z tych stanów nie ma wyjścia, a nie są zamknięte: " + ", ".join(dead_ends) + ".")
    return problems


@transaction.atomic
def publish_workflow(workflow):
    workflow = Workflow.objects.select_for_update().get(pk=workflow.pk)
    if workflow.status != Workflow.Status.DRAFT:
        raise ValidationError("Opublikować można tylko szkic.")
    problems = validate_workflow(workflow)
    if problems:
        raise ValidationError(problems)
    Workflow.objects.filter(code=workflow.code, status=Workflow.Status.PUBLISHED).update(
        status=Workflow.Status.ARCHIVED
    )
    workflow.status = Workflow.Status.PUBLISHED
    workflow.published_at = timezone.now()
    workflow.save(update_fields=["status", "published_at"])
    return workflow


@transaction.atomic
def create_draft(source):
    """Nowy szkic jako kopia wskazanej wersji (stany i przejścia)."""
    if Workflow.objects.filter(code=source.code, status=Workflow.Status.DRAFT).exists():
        raise ValidationError("Szkic tego workflow już istnieje.")
    version = (Workflow.objects.filter(code=source.code).aggregate(m=Max("version"))["m"] or 0) + 1
    draft = Workflow.objects.create(
        code=source.code, version=version, name=source.name, description=source.description
    )
    mapping = {}
    for state in source.states.all():
        old_pk = state.pk
        state.pk = None
        state.workflow = draft
        state.save()
        mapping[old_pk] = state
    for t in source.transitions.all():
        t.pk = None
        t.workflow = draft
        t.from_state = mapping[t.from_state_id]
        t.to_state = mapping[t.to_state_id]
        t.save()
    return draft


@transaction.atomic
def create_workflow(code, name):
    """Nowy workflow (szkic v1) z typowym zestawem stanów i przejść do dalszej edycji."""
    workflow = Workflow.objects.create(code=code, name=name)
    states = {}
    for order, (state_code, state_name, category, initial, pauses) in enumerate(
        [
            ("nowe", "Nowe", State.Category.NEW, True, False),
            ("w_realizacji", "W realizacji", State.Category.OPEN, False, False),
            ("oczekuje", "Oczekuje", State.Category.WAITING, False, True),
            ("zamkniete", "Zamknięte", State.Category.CLOSED, False, False),
        ]
    ):
        states[state_code] = State.objects.create(
            workflow=workflow,
            code=state_code,
            name=state_name,
            category=category,
            is_initial=initial,
            pauses_sla=pauses,
            order=order,
        )
    for order, (src, dst, label, extra) in enumerate(
        [
            ("nowe", "w_realizacji", "Przyjmij", {}),
            ("nowe", "zamkniete", "Odrzuć", {"require_comment": True}),
            ("w_realizacji", "oczekuje", "Wstrzymaj", {"require_comment": True}),
            ("oczekuje", "w_realizacji", "Wznów", {}),
            ("w_realizacji", "zamkniete", "Zakończ", {"require_comment": True}),
            ("zamkniete", "w_realizacji", "Otwórz ponownie", {"require_comment": True, "allow_reporter": True}),
        ]
    ):
        Transition.objects.create(
            workflow=workflow, from_state=states[src], to_state=states[dst], name=label, order=order, **extra
        )
    return workflow
