"""Silnik reguł: wybiera obiekty/zgłoszenia, sprawdza warunek, wykonuje akcje."""

import datetime
import logging

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import actions as action_lib
from . import context as context_lib
from . import logic
from .business_time import elapsed_minutes
from .events import current_depth
from .models import Rule, RuleExecution, RuleRun

logger = logging.getLogger(__name__)


# --- wybór bytów ------------------------------------------------------------------------------


def targets(rule):
    from apps.catalog.models import Asset
    from apps.tickets.models import State, Ticket

    if rule.target == Rule.Target.TICKET:
        qs = Ticket.objects.exclude(state__category=State.Category.CLOSED).select_related(
            "state", "asset__object_type", "ticket_type", "assignee", "assignee_company", "reporter", "workflow"
        )
        if rule.scope_id:
            qs = qs.filter(asset__path__startswith=rule.scope.path)
        if rule.pk and rule.object_types.exists():
            qs = qs.filter(asset__object_type__in=rule.object_types.all())
        if rule.pk and rule.ticket_types.exists():
            qs = qs.filter(ticket_type__in=rule.ticket_types.all())
        if rule.trigger == Rule.Trigger.TIMER:
            qs = qs.exclude(state__pauses_sla=True)
        return qs.order_by("pk")

    qs = Asset.objects.filter(is_active=True).select_related("object_type")
    if rule.scope_id:
        qs = qs.filter(path__startswith=rule.scope.path)
    if rule.pk and rule.object_types.exists():
        qs = qs.filter(object_type__in=rule.object_types.all())
    return qs.order_by("path")


def _in_scope(rule, obj):
    return targets(rule).filter(pk=obj.pk).exists()


def _timer_start(rule, ticket):
    return {
        Rule.TimerBasis.STATE: ticket.state_changed_at,
        Rule.TimerBasis.ACTIVITY: ticket.last_activity_at,
        Rule.TimerBasis.CREATED: ticket.created_at,
    }[rule.timer_basis]


def _execution_key(rule, obj):
    if rule.trigger == Rule.Trigger.TIMER:
        # Raz na każde „wejście w stan” / każdą aktywność: nowa aktywność = nowy licznik.
        return f"{obj.pk}@{_timer_start(rule, obj).isoformat()}"
    if rule.once_per_target:
        return f"{obj._meta.label}:{obj.pk}"
    return None


# --- wykonanie reguły ---------------------------------------------------------------------------


def run_rule(rule, *, reason="", now=None, dry_run=False, only=None, depth=0):
    """Uruchamia regułę. `only`: lista konkretnych bytów (zdarzenia). Zwraca RuleRun.

    W symulacji (dry_run) nic nie jest zapisywane, a RuleRun nie trafia do bazy.
    """
    now = now or timezone.now()
    run = RuleRun(rule=rule, reason=reason or ("symulacja" if dry_run else ""))
    calendar = None
    if rule.trigger == Rule.Trigger.TIMER and rule.business_time:
        from .models import default_calendar

        calendar = rule.calendar or default_calendar()

    candidates = only if only is not None else targets(rule)
    for obj in candidates:
        run.checked += 1
        if run.actions_done >= rule.max_actions_per_run:
            run.log.append({"target": str(obj), "result": ["przerwano: osiągnięto limit akcji na uruchomienie"], "url": ""})
            break
        try:
            data = context_lib.build(obj, now)
            if rule.trigger == Rule.Trigger.TIMER:
                minutes = elapsed_minutes(_timer_start(rule, obj), now, calendar)
                data["elapsed_minutes"] = minutes
                if minutes < rule.timer_minutes:
                    continue
            if not logic.matches(rule.condition, data, now):
                continue
        except logic.LogicError as exc:
            run.error = f"Błąd warunku: {exc}"
            break
        run.matched += 1

        key = _execution_key(rule, obj)
        if key and RuleExecution.objects.filter(rule=rule, key=key).exists():
            run.skipped += 1
            continue
        results = _apply(rule, obj, data, key, dry_run, depth)
        run.log.append({"target": str(obj), "url": data.get("ticket", data["asset"])["url"], "result": results})
        if not dry_run and results and not results[0].startswith("BŁĄD"):
            run.actions_done += len(rule.actions)

    if not dry_run:
        rule.last_run_at = now
        rule.save(update_fields=["last_run_at"])
        run.save()
        # Historia: zostawiamy ostatnie 50 uruchomień reguły.
        old = rule.runs.order_by("-started_at", "-pk").values_list("pk", flat=True)[50:]
        RuleRun.objects.filter(pk__in=list(old)).delete()
    return run


def _apply(rule, obj, data, key, dry_run, depth):
    results = []
    token = current_depth.set(depth + 1)
    try:
        with transaction.atomic():
            if key and not dry_run:
                try:
                    with transaction.atomic():
                        RuleExecution.objects.create(rule=rule, key=key)
                except IntegrityError:
                    return ["pominięto: już wykonano (równoległe uruchomienie)"]
            for action in rule.actions:
                if not dry_run:
                    obj.refresh_from_db()  # poprzednia akcja mogła zmienić byt (np. stan)
                results.append(action_lib.execute(action, obj, data, dry_run=dry_run))
    except (action_lib.ActionError, logic.LogicError) as exc:
        # Błąd jednej akcji wycofuje wszystkie akcje reguły dla tego bytu (i ślad wykonania),
        # więc przy następnym uruchomieniu reguła spróbuje ponownie.
        logger.warning("Reguła %s, %s: %s", rule, obj, exc)
        return [f"BŁĄD: {exc}"]
    finally:
        current_depth.reset(token)
    return results


def simulate(rule, now=None):
    return run_rule(rule, now=now, dry_run=True)


# --- wyzwalacze ---------------------------------------------------------------------------------


def run_event(event, model, pk, depth=0, now=None):
    from django.apps import apps

    obj = apps.get_model(model).objects.filter(pk=pk).first()
    if obj is None:
        return
    for rule in Rule.objects.filter(is_active=True, trigger=Rule.Trigger.EVENT, event=event):
        if _in_scope(rule, obj):
            run_rule(rule, reason=event, now=now, only=[obj], depth=depth)


def run_timers(now=None):
    for rule in Rule.objects.filter(is_active=True, trigger=Rule.Trigger.TIMER):
        run_rule(rule, reason="sprawdzenie czasów", now=now)


def next_run(rule, after):
    """Najbliższe uruchomienie reguły harmonogramowej po chwili `after` (czas lokalny)."""
    local = timezone.localtime(after)
    if rule.frequency == Rule.Frequency.HOURLY:
        minute = rule.at_time.minute if rule.at_time else 0
        candidate = local.replace(minute=minute, second=0, microsecond=0)
        if candidate <= local:
            candidate += datetime.timedelta(hours=1)
        return candidate
    at = rule.at_time or datetime.time(6, 0)
    candidate = timezone.make_aware(datetime.datetime.combine(local.date(), at), local.tzinfo)
    if rule.frequency == Rule.Frequency.WEEKLY:
        candidate += datetime.timedelta(days=(rule.weekday - candidate.weekday()) % 7)
        if candidate <= local:
            candidate += datetime.timedelta(days=7)
        return candidate
    if candidate <= local:
        candidate += datetime.timedelta(days=1)
    # Zmiana czasu (DST): przeliczamy godzinę ponownie dla właściwej daty.
    return timezone.make_aware(datetime.datetime.combine(candidate.date(), at), local.tzinfo)


def schedule_due(now=None):
    """Kolejkuje reguły harmonogramowe, których czas nadszedł. Zwraca liczbę zakolejkowanych."""
    from .jobs import enqueue

    now = now or timezone.now()
    queued = 0
    for rule in Rule.objects.filter(is_active=True, trigger=Rule.Trigger.SCHEDULE):
        if rule.next_run_at is None:
            Rule.objects.filter(pk=rule.pk).update(next_run_at=next_run(rule, now))
            continue
        if rule.next_run_at > now:
            continue
        # Warunek w UPDATE chroni przed podwójnym zakolejkowaniem przez dwa workery.
        updated = Rule.objects.filter(pk=rule.pk, next_run_at=rule.next_run_at).update(next_run_at=next_run(rule, now))
        if updated:
            enqueue("run_rule", {"rule_id": rule.pk, "reason": "harmonogram"})
            queued += 1
    return queued
