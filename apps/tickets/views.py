from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.access import permissions as perms
from apps.access import services as access
from apps.access.decorators import config_required
from apps.catalog.models import Asset

from . import services
from .forms import (
    AssignForm,
    StateFormSet,
    TicketCreateForm,
    TicketEditForm,
    TicketFilterForm,
    TicketTypeForm,
    TransitionForm,
    TransitionFormSet,
    WorkflowCreateForm,
    WorkflowForm,
)
from .models import State, Ticket, TicketType, Workflow


def _get_ticket(request, number):
    ticket = get_object_or_404(
        Ticket.objects.select_related(
            "state", "asset", "ticket_type", "reporter", "assignee", "assignee_company", "workflow"
        ),
        number=number,
    )
    if not services.can_view(request.user, ticket):
        raise PermissionDenied
    return ticket


@login_required
def ticket_list(request):
    form = TicketFilterForm(request.GET or None)
    tickets = services.tickets_for(request.user).select_related("state", "asset", "assignee", "ticket_type")
    data = form.cleaned_data if form.is_valid() else {}
    status = data.get("status") or "open"
    if status == "open":
        tickets = tickets.exclude(state__category=State.Category.CLOSED)
    elif status == "closed":
        tickets = tickets.filter(state__category=State.Category.CLOSED)
    scope = data.get("scope") or "all"
    if scope == "mine":
        condition = Q(assignee=request.user)
        if request.user.company_id:
            condition |= Q(assignee_company_id=request.user.company_id)
        tickets = tickets.filter(condition)
    elif scope == "reported":
        tickets = tickets.filter(reporter=request.user)
    if data.get("q"):
        q = data["q"]
        tickets = tickets.filter(Q(number__icontains=q) | Q(title__icontains=q) | Q(asset__name__icontains=q))
    page = Paginator(tickets.order_by("-priority", "-created_at"), 50).get_page(request.GET.get("strona"))
    return render(
        request,
        "tickets/ticket_list.html",
        {"form": form, "page": page, "can_create": access.has_perm(request.user, perms.TICKET_CREATE)},
    )


@login_required
def ticket_create(request):
    asset = None
    asset_id = request.GET.get("obiekt") or request.POST.get("asset")
    if asset_id:
        try:
            asset = Asset.objects.get(pk=asset_id)
        except (Asset.DoesNotExist, ValidationError, ValueError):
            asset = None
        if asset is not None and not access.has_perm(request.user, perms.TICKET_CREATE, asset):
            raise PermissionDenied
    if not access.has_perm(request.user, perms.TICKET_CREATE):
        raise PermissionDenied

    form = TicketCreateForm(request.POST or None, request.FILES or None, user=request.user, asset=asset)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            ticket = services.create_ticket(
                request.user,
                ticket_type=data["ticket_type"],
                asset=data["asset"],
                title=data["title"],
                description=data["description"],
                priority=data["priority"],
                due_date=data["due_date"],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            from apps.activity.models import Attachment

            for upload in data["photos"]:
                Attachment.objects.create(
                    entity=ticket, file=upload, original_name=upload.name[:255], size=upload.size,
                    mime_type=(upload.content_type or "")[:100], uploaded_by=request.user,
                )
            messages.success(request, f"Utworzono zgłoszenie {ticket.number}.")
            return redirect(ticket)
    return render(request, "tickets/ticket_form.html", {"form": form, "asset": asset})


@login_required
def ticket_detail(request, number):
    from apps.activity.views import activity_context

    ticket = _get_ticket(request, number)
    user = request.user
    can_manage = access.has_perm(user, perms.TICKET_HANDLE, ticket.asset)
    transitions = [
        (t, TransitionForm(initial={"transition": t.pk}, prefix=f"t{t.pk}"))
        for t in services.available_transitions(user, ticket)
    ]
    return render(
        request,
        "tickets/ticket_detail.html",
        {
            "ticket": ticket,
            "transitions": transitions,
            "can_manage": can_manage,
            "can_internal": services.can_see_internal(user, ticket),
            "assign_form": AssignForm(
                initial={"assignee": ticket.assignee_id, "company": ticket.assignee_company_id}
            )
            if can_manage
            else None,
            "events": ticket.events.select_related("actor", "from_state", "to_state"),
            "can_view_asset": access.has_perm(user, perms.ASSET_VIEW, ticket.asset),
            **activity_context(request, ticket),
        },
    )


@login_required
@require_POST
def ticket_transition(request, number, transition_id):
    ticket = _get_ticket(request, number)
    transition = get_object_or_404(ticket.workflow.transitions, pk=transition_id)
    form = TransitionForm(request.POST, prefix=f"t{transition.pk}")
    if not form.is_valid():
        messages.error(request, "Niepoprawne dane formularza.")
        return redirect(ticket)
    try:
        services.perform_transition(
            request.user,
            ticket,
            transition,
            comment=form.cleaned_data["comment"],
            comment_internal=form.cleaned_data["comment_internal"],
        )
    except ValidationError as exc:
        for message in exc.messages:
            messages.error(request, message)
    else:
        messages.success(request, f"{transition.name}: zgłoszenie jest teraz w stanie „{transition.to_state}”.")
    return redirect(ticket)


@login_required
@require_POST
def ticket_assign(request, number):
    ticket = _get_ticket(request, number)
    form = AssignForm(request.POST)
    if form.is_valid():
        try:
            services.assign(request.user, ticket, form.cleaned_data["assignee"], form.cleaned_data["company"])
        except ValidationError as exc:
            for message in exc.messages:
                messages.error(request, message)
        else:
            messages.success(request, "Zapisano przypisanie.")
    return redirect(ticket)


@login_required
def ticket_edit(request, number):
    ticket = _get_ticket(request, number)
    if not services.can_handle(request.user, ticket):
        raise PermissionDenied
    form = TicketEditForm(request.POST or None, instance=ticket)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            services.record_edit(request.user, ticket, [form.fields[f].label for f in form.changed_data])
        messages.success(request, "Zapisano zmiany.")
        return redirect(ticket)
    return render(request, "tickets/ticket_edit.html", {"form": form, "ticket": ticket})


# --- konfiguracja: typy zgłoszeń i workflow ---------------------------------------------------


@config_required
def config_index(request):
    workflows = Workflow.objects.order_by("code", "-version")
    grouped = {}
    for workflow in workflows:
        grouped.setdefault(workflow.code, []).append(workflow)
    return render(
        request,
        "tickets/config_index.html",
        {"ticket_types": TicketType.objects.all(), "workflows": grouped, "create_form": WorkflowCreateForm()},
    )


@config_required
def ticket_type_edit(request, pk=None):
    ticket_type = get_object_or_404(TicketType, pk=pk) if pk else TicketType()
    form = TicketTypeForm(request.POST or None, instance=ticket_type)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Zapisano typ zgłoszenia.")
        return redirect("tickets:config")
    return render(request, "tickets/ticket_type_form.html", {"form": form, "ticket_type": ticket_type})


@config_required
@require_POST
def workflow_create(request):
    form = WorkflowCreateForm(request.POST)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return redirect("tickets:config")
    workflow = services.create_workflow(form.cleaned_data["code"], form.cleaned_data["name"])
    messages.success(request, "Utworzono szkic workflow z typowymi stanami. Dostosuj go i opublikuj.")
    return redirect(workflow)


@config_required
def workflow_edit(request, pk):
    workflow = get_object_or_404(Workflow, pk=pk)
    editable = workflow.is_editable
    data = request.POST if request.method == "POST" and editable else None
    form = WorkflowForm(data, instance=workflow)
    states = StateFormSet(data, instance=workflow, prefix="states")
    transitions = TransitionFormSet(data, instance=workflow, prefix="trans", form_kwargs={"workflow": workflow})

    if data is not None and form.is_valid() and states.is_valid() and transitions.is_valid():
        with transaction.atomic():
            form.save()
            states.save()
            transitions.save()
        if "publish" in request.POST:
            try:
                services.publish_workflow(workflow)
            except ValidationError as exc:
                for message in exc.messages:
                    messages.error(request, message)
            else:
                messages.success(request, f"Opublikowano wersję {workflow.version}.")
        else:
            messages.success(request, "Zapisano szkic.")
        return redirect(workflow)

    if not editable:
        for formset in (states, transitions):
            for f in formset.forms:
                for field in f.fields.values():
                    field.disabled = True
        for field in form.fields.values():
            field.disabled = True

    return render(
        request,
        "tickets/workflow_form.html",
        {
            "workflow": workflow,
            "form": form,
            "states": states,
            "transitions": transitions,
            "editable": editable,
            "problems": services.validate_workflow(workflow),
            "versions": Workflow.objects.filter(code=workflow.code).order_by("-version"),
            "open_tickets": Ticket.objects.filter(workflow=workflow)
            .exclude(state__category=State.Category.CLOSED)
            .count(),
        },
    )


@config_required
@require_POST
def workflow_new_version(request, pk):
    workflow = get_object_or_404(Workflow, pk=pk)
    try:
        draft = services.create_draft(workflow)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect(workflow)
    return redirect(draft)
