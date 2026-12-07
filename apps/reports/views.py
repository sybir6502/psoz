import csv

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from . import services
from .forms import ReportForm


def _filters(request):
    form = ReportForm(request.GET or None, user=request.user)
    data = form.cleaned_data if form.is_bound and form.is_valid() else {}
    qs = services.base_queryset(request.user, data.get("asset"), data.get("ticket_type"))
    date_from, date_to = form.period()
    return form, qs, date_from, date_to


@login_required
def report(request):
    form, qs, date_from, date_to = _filters(request)
    return render(
        request,
        "reports/report.html",
        {
            "form": form,
            "date_from": date_from,
            "date_to": date_to,
            "s": services.summary(qs, date_from, date_to),
            "query": request.GET.urlencode(),
        },
    )


def _who(user):
    return (user.get_full_name() or user.username) if user else ""


def _local(value, fmt="%Y-%m-%d %H:%M"):
    return timezone.localtime(value).strftime(fmt) if value else ""


@login_required
def export_csv(request):
    """Zgłoszenia utworzone w wybranym okresie – CSV dla Excela (średnik, UTF-8 z BOM)."""
    _form, qs, date_from, date_to = _filters(request)
    start, end = services._bounds(date_from, date_to)
    tickets = (
        qs.filter(created_at__gte=start, created_at__lt=end)
        .select_related("ticket_type", "asset", "state", "reporter", "assignee", "assignee_company")
        .order_by("created_at")
    )
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="zgloszenia_{date_from}_{date_to}.csv"'
    response.write("﻿")
    writer = csv.writer(response, delimiter=";")
    writer.writerow([
        "Numer", "Tytuł", "Typ", "Obiekt", "Oznaczenie obiektu", "Stan", "Priorytet", "Zgłaszający",
        "Przypisany", "Firma", "Utworzono", "Termin", "Zamknięto", "Czas do zamknięcia [h]",
    ])
    for t in tickets.iterator():
        hours = round((t.closed_at - t.created_at).total_seconds() / 3600, 1) if t.closed_at else ""
        writer.writerow([
            t.number, _safe(t.title), t.ticket_type.name, _safe(t.asset.name), t.asset.code, t.state.name,
            t.get_priority_display(), _who(t.reporter) or "system", _who(t.assignee), t.assignee_company or "",
            _local(t.created_at), t.due_date or "", _local(t.closed_at), str(hours).replace(".", ","),
        ])
    return response


def _safe(text):
    """Excel traktuje komórkę zaczynającą się od =, +, -, @ jako formułę (CSV injection)."""
    text = str(text or "")
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
