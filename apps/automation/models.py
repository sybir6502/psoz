from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Job(models.Model):
    """Zadanie do wykonania w tle przez workera (`manage.py run_worker`).

    Kolejka siedzi w tej samej bazie co dane: bez Redisa i brokera. Przy kilkudziesięciu
    użytkownikach i kilku zdarzeniach dziennie to w zupełności wystarcza.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "oczekuje"
        RUNNING = "running", "w trakcie"
        DONE = "done", "wykonane"
        FAILED = "failed", "błąd"

    kind = models.CharField("rodzaj", max_length=50)
    payload = models.JSONField("dane", default=dict, blank=True)
    status = models.CharField("status", max_length=10, choices=Status.choices, default=Status.PENDING)
    run_at = models.DateTimeField("wykonać od", default=timezone.now, db_index=True)
    attempts = models.PositiveSmallIntegerField("próby", default=0)
    max_attempts = models.PositiveSmallIntegerField("limit prób", default=5)
    last_error = models.TextField("ostatni błąd", blank=True)
    created_at = models.DateTimeField("utworzono", auto_now_add=True)
    started_at = models.DateTimeField("rozpoczęto", null=True, blank=True)
    finished_at = models.DateTimeField("zakończono", null=True, blank=True)

    class Meta:
        verbose_name = "zadanie w tle"
        verbose_name_plural = "zadania w tle"
        ordering = ["run_at", "pk"]
        indexes = [models.Index(fields=["status", "run_at"])]

    def __str__(self):
        return f"{self.kind} #{self.pk} ({self.get_status_display()})"


class BusinessCalendar(models.Model):
    """Kalendarz roboczy: godziny pracy w dni tygodnia i dni wolne. Liczy czas SLA."""

    WEEKDAYS = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]

    name = models.CharField("nazwa", max_length=100, unique=True)
    # {"0": ["08:00", "16:00"], ...}; brak klucza = dzień wolny. 0 = poniedziałek.
    hours = models.JSONField("godziny pracy", default=dict, blank=True)
    polish_holidays = models.BooleanField("polskie święta ustawowe", default=True)
    is_default = models.BooleanField("domyślny", default=False)

    class Meta:
        verbose_name = "kalendarz roboczy"
        verbose_name_plural = "kalendarze robocze"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["is_default"], condition=models.Q(is_default=True), name="automation_one_default_calendar"
            )
        ]

    def __str__(self):
        return self.name

    def clean(self):
        for key, span in (self.hours or {}).items():
            if key not in {str(i) for i in range(7)}:
                raise ValidationError({"hours": f"Nieprawidłowy dzień tygodnia: {key}"})
            try:
                start, end = (timezone.datetime.strptime(v, "%H:%M").time() for v in span)
            except (TypeError, ValueError):
                raise ValidationError({"hours": f"Godziny w formacie GG:MM, np. 08:00 (dzień {key})."})
            if start >= end:
                raise ValidationError({"hours": "Godzina końca musi być późniejsza niż początku."})


class Holiday(models.Model):
    calendar = models.ForeignKey(BusinessCalendar, on_delete=models.CASCADE, related_name="holidays")
    date = models.DateField("data")
    name = models.CharField("nazwa", max_length=100, blank=True)

    class Meta:
        verbose_name = "dzień wolny"
        verbose_name_plural = "dni wolne"
        ordering = ["date"]
        constraints = [models.UniqueConstraint(fields=["calendar", "date"], name="automation_holiday_unique")]

    def __str__(self):
        return f"{self.date} {self.name}"


class Rule(models.Model):
    """Reguła „Kiedy / Jeśli / Wtedy”."""

    class Trigger(models.TextChoices):
        SCHEDULE = "schedule", "według harmonogramu"
        EVENT = "event", "po zdarzeniu"
        TIMER = "timer", "po upływie czasu (SLA, eskalacja)"

    class Target(models.TextChoices):
        ASSET = "asset", "obiekty"
        TICKET = "ticket", "zgłoszenia"

    class Frequency(models.TextChoices):
        HOURLY = "hourly", "co godzinę"
        DAILY = "daily", "codziennie"
        WEEKLY = "weekly", "co tydzień"

    class Event(models.TextChoices):
        TICKET_CREATED = "ticket.created", "utworzono zgłoszenie"
        TICKET_TRANSITION = "ticket.transition", "zmiana stanu zgłoszenia"
        TICKET_ASSIGNED = "ticket.assigned", "przypisano zgłoszenie"
        TICKET_COMMENTED = "ticket.commented", "komentarz w zgłoszeniu"
        ASSET_CREATED = "asset.created", "dodano obiekt"
        ASSET_UPDATED = "asset.updated", "zmieniono obiekt"

    class TimerBasis(models.TextChoices):
        STATE = "state", "od wejścia w bieżący stan"
        ACTIVITY = "activity", "od ostatniej aktywności (zmiana, komentarz)"
        CREATED = "created", "od utworzenia zgłoszenia"

    name = models.CharField("nazwa", max_length=150)
    description = models.TextField("opis", blank=True)
    is_active = models.BooleanField("aktywna", default=True)
    trigger = models.CharField("kiedy", max_length=10, choices=Trigger.choices, default=Trigger.SCHEDULE)
    target = models.CharField("dotyczy", max_length=10, choices=Target.choices, default=Target.ASSET)

    frequency = models.CharField("częstotliwość", max_length=10, choices=Frequency.choices, blank=True)
    at_time = models.TimeField("o godzinie", null=True, blank=True)
    weekday = models.PositiveSmallIntegerField(
        "dzień tygodnia", null=True, blank=True, choices=list(enumerate(BusinessCalendar.WEEKDAYS))
    )
    next_run_at = models.DateTimeField("następne uruchomienie", null=True, blank=True, db_index=True)

    event = models.CharField("zdarzenie", max_length=30, choices=Event.choices, blank=True)

    timer_basis = models.CharField("liczony", max_length=10, choices=TimerBasis.choices, blank=True)
    timer_minutes = models.PositiveIntegerField("po ilu minutach", null=True, blank=True)
    business_time = models.BooleanField("tylko czas roboczy", default=True)
    calendar = models.ForeignKey(
        BusinessCalendar, on_delete=models.PROTECT, null=True, blank=True, verbose_name="kalendarz"
    )

    scope = models.ForeignKey(
        "catalog.Asset",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="tylko w obiekcie",
        help_text="Reguła dotyczy tego obiektu i jego podobiektów. Puste = wszystkie.",
    )
    object_types = models.ManyToManyField("catalog.ObjectType", blank=True, verbose_name="tylko typy obiektów")
    ticket_types = models.ManyToManyField("tickets.TicketType", blank=True, verbose_name="tylko typy zgłoszeń")

    condition = models.JSONField("warunek (JSONLogic)", default=dict, blank=True)
    condition_rows = models.JSONField("warunek (wiersze edytora)", default=list, blank=True)
    condition_mode = models.CharField("łączenie warunków", max_length=3, default="and")
    actions = models.JSONField("akcje", default=list, blank=True)

    once_per_target = models.BooleanField(
        "tylko raz dla każdego obiektu/zgłoszenia",
        default=False,
        help_text="Np. jednorazowe przypomnienie. Reguły czasowe i tak działają raz na każde wejście w stan.",
    )
    max_actions_per_run = models.PositiveIntegerField("limit akcji na uruchomienie", default=50)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_run_at = models.DateTimeField("ostatnie uruchomienie", null=True, blank=True)

    class Meta:
        verbose_name = "reguła"
        verbose_name_plural = "reguły"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        errors = {}
        if self.trigger == self.Trigger.SCHEDULE:
            if not self.frequency:
                errors["frequency"] = "Wybierz częstotliwość."
            if self.frequency in (self.Frequency.DAILY, self.Frequency.WEEKLY) and self.at_time is None:
                errors["at_time"] = "Podaj godzinę."
            if self.frequency == self.Frequency.WEEKLY and self.weekday is None:
                errors["weekday"] = "Wybierz dzień tygodnia."
        elif self.trigger == self.Trigger.EVENT:
            if not self.event:
                errors["event"] = "Wybierz zdarzenie."
            else:
                self.target = self.Target.TICKET if self.event.startswith("ticket.") else self.Target.ASSET
        elif self.trigger == self.Trigger.TIMER:
            self.target = self.Target.TICKET
            if not self.timer_basis:
                errors["timer_basis"] = "Wybierz, od kiedy liczyć czas."
            if not self.timer_minutes:
                errors["timer_minutes"] = "Podaj czas w minutach."
        if errors:
            raise ValidationError(errors)


class RuleRun(models.Model):
    """Jedno uruchomienie reguły (albo symulacja) – do podglądu, co reguła zrobiła."""

    rule = models.ForeignKey(Rule, on_delete=models.CASCADE, related_name="runs")
    started_at = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=100, blank=True)
    checked = models.PositiveIntegerField("sprawdzono", default=0)
    matched = models.PositiveIntegerField("pasuje", default=0)
    actions_done = models.PositiveIntegerField("wykonane akcje", default=0)
    skipped = models.PositiveIntegerField("pominięte (już wykonane)", default=0)
    log = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at", "-pk"]


class RuleExecution(models.Model):
    """Ślad wykonania reguły dla bytu: chroni przed powtórnym wykonaniem (idempotencja)."""

    rule = models.ForeignKey(Rule, on_delete=models.CASCADE, related_name="executions")
    key = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["rule", "key"], name="automation_execution_unique")]


def default_calendar():
    calendar = BusinessCalendar.objects.filter(is_default=True).first()
    if calendar is None:
        calendar, _ = BusinessCalendar.objects.get_or_create(
            name="Standardowy (pn–pt 8–16)",
            defaults={"hours": {str(d): ["08:00", "16:00"] for d in range(5)}, "is_default": True},
        )
    return calendar
