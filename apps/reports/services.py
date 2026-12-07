"""Zestawienia zgłoszeń. Zawsze liczone tylko na zgłoszeniach widocznych dla użytkownika."""

import datetime
import statistics

from django.db.models import Count, Q
from django.utils import timezone

from apps.tickets.models import State, Ticket
from apps.tickets.services import tickets_for


def base_queryset(user, asset=None, ticket_type=None):
    qs = Ticket.objects.filter(pk__in=tickets_for(user).values("pk"))
    if asset is not None:
        qs = qs.filter(asset__path__startswith=asset.path)
    if ticket_type is not None:
        qs = qs.filter(ticket_type=ticket_type)
    return qs


def _bounds(date_from, date_to):
    tz = timezone.get_current_timezone()
    start = datetime.datetime.combine(date_from, datetime.time.min, tzinfo=tz)
    end = datetime.datetime.combine(date_to + datetime.timedelta(days=1), datetime.time.min, tzinfo=tz)
    return start, end


def _hours(tickets):
    return [(t.closed_at - t.created_at).total_seconds() / 3600 for t in tickets if t.closed_at]


def _fmt_hours(values):
    if not values:
        return None
    return {"avg": sum(values) / len(values), "median": statistics.median(values)}


def summary(qs, date_from, date_to):
    start, end = _bounds(date_from, date_to)
    created = qs.filter(created_at__gte=start, created_at__lt=end)
    closed = qs.filter(closed_at__gte=start, closed_at__lt=end)
    open_now = qs.exclude(state__category=State.Category.CLOSED)
    today = timezone.localdate()
    closed_list = list(closed.only("created_at", "closed_at", "ticket_type_id", "assignee_id"))

    by_type = {}
    for row in created.values("ticket_type__name").annotate(n=Count("pk")):
        by_type.setdefault(row["ticket_type__name"], {"created": 0, "closed": 0, "hours": []})["created"] = row["n"]
    names = dict(qs.values_list("ticket_type_id", "ticket_type__name").distinct())
    for t in closed_list:
        entry = by_type.setdefault(names.get(t.ticket_type_id, "?"), {"created": 0, "closed": 0, "hours": []})
        entry["closed"] += 1
        entry["hours"].append((t.closed_at - t.created_at).total_seconds() / 3600)
    types = [
        {"name": name, "created": v["created"], "closed": v["closed"], "time": _fmt_hours(v["hours"])}
        for name, v in sorted(by_type.items(), key=lambda kv: -kv[1]["created"])
    ]

    states = list(
        open_now.values("state__name", "state__category").annotate(n=Count("pk")).order_by("state__category", "-n")
    )
    assets = list(
        created.values("asset_id", "asset__name", "asset__code").annotate(n=Count("pk")).order_by("-n", "asset__name")[:15]
    )
    people = list(
        qs.filter(Q(pk__in=open_now.values("pk")) | Q(pk__in=closed.values("pk")))
        .exclude(assignee=None)
        .values("assignee__username", "assignee__first_name", "assignee__last_name")
        .annotate(
            open=Count("pk", filter=~Q(state__category=State.Category.CLOSED)),
            closed=Count("pk", filter=Q(closed_at__gte=start, closed_at__lt=end)),
        )
        .order_by("-open", "-closed")[:20]
    )
    return {
        "created": created.count(),
        "closed": len(closed_list),
        "open": open_now.count(),
        "overdue": open_now.filter(due_date__lt=today).count(),
        "unassigned": open_now.filter(assignee=None, assignee_company=None).count(),
        "time": _fmt_hours(_hours(closed_list)),
        "types": types,
        "states": states,
        "assets": assets,
        "people": people,
        "months": months(qs, date_to),
    }


def months(qs, date_to, count=12):
    """Utworzone i zamknięte w ostatnich `count` miesiącach (do miesiąca daty końcowej)."""
    first = date_to.replace(day=1)
    periods = []
    for _ in range(count):
        periods.append(first)
        first = (first - datetime.timedelta(days=1)).replace(day=1)
    periods.reverse()
    tz = timezone.get_current_timezone()
    start = datetime.datetime.combine(periods[0], datetime.time.min, tzinfo=tz)
    created = [timezone.localtime(d).date().replace(day=1) for d in qs.filter(created_at__gte=start).values_list("created_at", flat=True)]
    closed = [timezone.localtime(d).date().replace(day=1) for d in qs.filter(closed_at__gte=start).values_list("closed_at", flat=True)]
    rows = [{"month": p, "created": created.count(p), "closed": closed.count(p)} for p in periods]
    peak = max([1] + [max(r["created"], r["closed"]) for r in rows])
    for r in rows:
        r["created_pct"] = round(100 * r["created"] / peak)
        r["closed_pct"] = round(100 * r["closed"] / peak)
    return rows
