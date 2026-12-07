from django.contrib import messages
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.access.decorators import config_required

from . import engine, jobs
from .context import field_suggestions
from .forms import ActionForm, ActionFormSet, CalendarForm, ConditionRowFormSet, HolidayFormSet, RuleForm, save_rule
from .holidays import polish_holidays
from .models import Job, Rule, default_calendar


@config_required
def rule_list(request):
    rules = Rule.objects.order_by("-is_active", "name")
    return render(request, "automation/rule_list.html", {"rules": rules, "section": "automation"})


@config_required
def rule_edit(request, pk=None):
    rule = get_object_or_404(Rule, pk=pk) if pk else Rule()
    data = request.POST if request.method == "POST" else None
    form = RuleForm(data, instance=rule)
    rows = ConditionRowFormSet(data, prefix="cond", initial=rule.condition_rows or None)
    actions = ActionFormSet(
        data, prefix="act", initial=[ActionForm.initial_from(a) for a in rule.actions] or None
    )
    if data is not None and form.is_valid() and rows.is_valid() and actions.is_valid():
        with transaction.atomic():
            rule = save_rule(form, rows, actions)
        if "simulate" in request.POST:
            return redirect("automation:rule_simulate", pk=rule.pk)
        messages.success(request, f"Zapisano regułę „{rule}”.")
        return redirect("automation:rule_edit", pk=rule.pk)
    return render(
        request,
        "automation/rule_form.html",
        {
            "rule": rule,
            "form": form,
            "rows": rows,
            "actions": actions,
            "fields": field_suggestions(),
            "runs": rule.runs.all()[:10] if rule.pk else [],
        },
    )


@config_required
def rule_simulate(request, pk):
    rule = get_object_or_404(Rule, pk=pk)
    run = engine.simulate(rule)
    return render(request, "automation/rule_simulate.html", {"rule": rule, "run": run})


@config_required
@require_POST
def rule_run_now(request, pk):
    rule = get_object_or_404(Rule, pk=pk)
    jobs.enqueue("run_rule", {"rule_id": rule.pk, "reason": f"ręcznie: {request.user.username}"})
    messages.success(request, "Reguła została dodana do kolejki; worker wykona ją za chwilę.")
    return redirect("automation:rule_edit", pk=rule.pk)


@config_required
@require_POST
def rule_delete(request, pk):
    rule = get_object_or_404(Rule, pk=pk)
    name = str(rule)
    rule.delete()
    messages.success(request, f"Usunięto regułę „{name}”.")
    return redirect("automation:rule_list")


@config_required
def calendar_edit(request):
    calendar = default_calendar()
    data = request.POST if request.method == "POST" else None
    form = CalendarForm(data, instance=calendar)
    holidays = HolidayFormSet(data, instance=calendar, prefix="hol")
    if data is not None and form.is_valid() and holidays.is_valid():
        with transaction.atomic():
            form.save()
            holidays.save()
        messages.success(request, "Zapisano kalendarz.")
        return redirect("automation:calendar")
    from django.utils import timezone

    year = timezone.localdate().year
    return render(
        request,
        "automation/calendar.html",
        {
            "form": form,
            "holidays": holidays,
            "polish": sorted(polish_holidays(year).items()),
            "year": year,
        },
    )


@config_required
def queue(request):
    counts = dict(Job.objects.values_list("status").annotate(n=Count("pk")))
    return render(
        request,
        "automation/queue.html",
        {
            "counts": [(label, counts.get(value, 0)) for value, label in Job.Status.choices],
            "failed": Job.objects.filter(status=Job.Status.FAILED).order_by("-finished_at")[:50],
            "pending": Job.objects.filter(status__in=[Job.Status.PENDING, Job.Status.RUNNING])[:50],
        },
    )


@config_required
@require_POST
def job_retry(request, pk):
    jobs.retry(get_object_or_404(Job, pk=pk))
    messages.success(request, "Zadanie wróciło do kolejki.")
    return redirect("automation:queue")
