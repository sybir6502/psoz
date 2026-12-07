from django.conf import settings
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.access import permissions as perms
from apps.catalog.models import validate_code


class Workflow(models.Model):
    """Wersja procesu obsługi zgłoszeń: stany i przejścia między nimi.

    Opublikowanej wersji się nie zmienia. Zmiany robi się w szkicu nowej wersji;
    po publikacji nowe zgłoszenia idą nową wersją, a otwarte zostają na swojej.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "szkic"
        PUBLISHED = "published", "opublikowany"
        ARCHIVED = "archived", "archiwalny"

    code = models.CharField("kod", max_length=50, validators=[validate_code])
    version = models.PositiveIntegerField("wersja", default=1)
    name = models.CharField("nazwa", max_length=100)
    description = models.TextField("opis", blank=True)
    status = models.CharField("status", max_length=10, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField("utworzono", auto_now_add=True)
    published_at = models.DateTimeField("opublikowano", null=True, blank=True)

    class Meta:
        verbose_name = "workflow"
        verbose_name_plural = "workflow"
        ordering = ["code", "-version"]
        constraints = [
            models.UniqueConstraint(fields=["code", "version"], name="tickets_workflow_code_version"),
            models.UniqueConstraint(
                fields=["code"], condition=Q(status="published"), name="tickets_workflow_one_published"
            ),
            models.UniqueConstraint(fields=["code"], condition=Q(status="draft"), name="tickets_workflow_one_draft"),
        ]

    def __str__(self):
        return f"{self.name} (v{self.version}, {self.get_status_display()})"

    @property
    def is_editable(self):
        return self.status == self.Status.DRAFT

    def get_absolute_url(self):
        return reverse("tickets:workflow_edit", args=[self.pk])

    @property
    def initial_state(self):
        return self.states.filter(is_initial=True).first()


class State(models.Model):
    class Category(models.TextChoices):
        NEW = "new", "nowe"
        OPEN = "open", "w toku"
        WAITING = "waiting", "oczekuje"
        CLOSED = "closed", "zamknięte"

    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="states")
    code = models.CharField("kod", max_length=50, validators=[validate_code])
    name = models.CharField("nazwa", max_length=100)
    category = models.CharField("kategoria", max_length=10, choices=Category.choices, default=Category.OPEN)
    is_initial = models.BooleanField("początkowy", default=False)
    pauses_sla = models.BooleanField(
        "wstrzymuje SLA", default=False, help_text="Np. „czeka na dostawcę”. Wykorzystywane przy eskalacjach."
    )
    order = models.PositiveIntegerField("kolejność", default=0)

    class Meta:
        verbose_name = "stan"
        verbose_name_plural = "stany"
        ordering = ["workflow", "order", "pk"]
        constraints = [models.UniqueConstraint(fields=["workflow", "code"], name="tickets_state_unique_code")]

    def __str__(self):
        return self.name

    @property
    def is_closed(self):
        return self.category == self.Category.CLOSED


class Transition(models.Model):
    PERMISSION_CHOICES = [
        (perms.TICKET_HANDLE, "obsługa zgłoszeń"),
        (perms.TICKET_APPROVE, "zatwierdzanie zgłoszeń"),
        (perms.TICKET_CREATE, "tworzenie zgłoszeń"),
    ]

    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="transitions")
    name = models.CharField("nazwa przycisku", max_length=100)
    from_state = models.ForeignKey(State, on_delete=models.CASCADE, related_name="outgoing", verbose_name="ze stanu")
    to_state = models.ForeignKey(State, on_delete=models.CASCADE, related_name="incoming", verbose_name="do stanu")
    permission = models.CharField(
        "wymagane uprawnienie", max_length=30, choices=PERMISSION_CHOICES, default=perms.TICKET_HANDLE
    )
    allow_reporter = models.BooleanField(
        "może też zgłaszający", default=False, help_text="Np. „Potwierdź naprawę” albo „Otwórz ponownie”."
    )
    require_comment = models.BooleanField("wymaga komentarza", default=False)
    require_assignee = models.BooleanField("wymaga przypisanej osoby lub firmy", default=False)
    order = models.PositiveIntegerField("kolejność", default=0)

    class Meta:
        verbose_name = "przejście"
        verbose_name_plural = "przejścia"
        ordering = ["workflow", "order", "pk"]

    def __str__(self):
        return f"{self.from_state} → {self.to_state}: {self.name}"


class TicketType(models.Model):
    code = models.CharField("kod", max_length=50, unique=True, validators=[validate_code])
    name = models.CharField("nazwa", max_length=100)
    description = models.TextField("opis", blank=True)
    workflow_code = models.CharField(
        "workflow", max_length=50, help_text="Kod workflow; zgłoszenia dostają jego aktualnie opublikowaną wersję."
    )
    object_types = models.ManyToManyField(
        "catalog.ObjectType",
        blank=True,
        verbose_name="dla typów obiektów",
        help_text="Puste: dla wszystkich obiektów.",
    )
    is_active = models.BooleanField("aktywny", default=True)
    order = models.PositiveIntegerField("kolejność", default=0)

    class Meta:
        verbose_name = "typ zgłoszenia"
        verbose_name_plural = "typy zgłoszeń"
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    def current_workflow(self):
        return Workflow.objects.filter(code=self.workflow_code, status=Workflow.Status.PUBLISHED).first()


class TicketCounter(models.Model):
    """Licznik numerów zgłoszeń w danym roku (blokowany przy nadawaniu numeru)."""

    year = models.PositiveIntegerField(primary_key=True)
    value = models.PositiveIntegerField(default=0)


class Ticket(models.Model):
    class Priority(models.IntegerChoices):
        LOW = 1, "niski"
        NORMAL = 2, "normalny"
        HIGH = 3, "wysoki"
        CRITICAL = 4, "krytyczny"

    number = models.CharField("numer", max_length=20, unique=True, editable=False)
    ticket_type = models.ForeignKey(TicketType, on_delete=models.PROTECT, verbose_name="typ")
    workflow = models.ForeignKey(Workflow, on_delete=models.PROTECT, editable=False)
    state = models.ForeignKey(State, on_delete=models.PROTECT, verbose_name="stan")
    title = models.CharField("tytuł", max_length=200)
    description = models.TextField("opis", blank=True)
    asset = models.ForeignKey(
        "catalog.Asset", on_delete=models.PROTECT, related_name="tickets", verbose_name="obiekt"
    )
    priority = models.PositiveSmallIntegerField("priorytet", choices=Priority.choices, default=Priority.NORMAL)
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reported_tickets",
        verbose_name="zgłaszający",
        help_text="Puste: zgłoszenie utworzyła reguła automatyczna.",
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_tickets",
        verbose_name="przypisany",
    )
    assignee_company = models.ForeignKey(
        "accounts.Company",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tickets",
        verbose_name="firma zewnętrzna",
    )
    due_date = models.DateField("termin", null=True, blank=True)
    created_at = models.DateTimeField("utworzono", auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField("zmieniono", auto_now=True)
    state_changed_at = models.DateTimeField("zmiana stanu", auto_now_add=True)
    last_activity_at = models.DateTimeField("ostatnia aktywność", default=timezone.now)
    closed_at = models.DateTimeField("zamknięto", null=True, blank=True)

    class Meta:
        verbose_name = "zgłoszenie"
        verbose_name_plural = "zgłoszenia"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.number} {self.title}"

    def get_absolute_url(self):
        return reverse("tickets:ticket_detail", args=[self.number])

    @property
    def is_closed(self):
        return self.state.is_closed


class TicketEvent(models.Model):
    """Historia zgłoszenia: utworzenie, zmiany stanu, przypisania, edycje."""

    class Kind(models.TextChoices):
        CREATED = "created", "utworzenie"
        TRANSITION = "transition", "zmiana stanu"
        ASSIGNED = "assigned", "przypisanie"
        EDITED = "edited", "edycja"

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    from_state = models.ForeignKey(State, on_delete=models.PROTECT, null=True, related_name="+")
    to_state = models.ForeignKey(State, on_delete=models.PROTECT, null=True, related_name="+")
    transition_name = models.CharField(max_length=100, blank=True)
    data = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def describe(self):
        if self.kind == self.Kind.CREATED:
            return "utworzył(a) zgłoszenie"
        if self.kind == self.Kind.TRANSITION:
            return f"{self.transition_name}: {self.from_state} → {self.to_state}"
        if self.kind == self.Kind.ASSIGNED:
            return f"przypisanie: {self.data.get('assignee') or '—'}" + (
                f", firma: {self.data['company']}" if self.data.get("company") else ""
            )
        changed = ", ".join(self.data.get("fields", []))
        return f"zmienił(a): {changed}"
