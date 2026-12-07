from django.conf import settings
from django.db import models
from django.urls import reverse


class Idea(models.Model):
    """Propozycja nowej funkcji lub usprawnienia zgłoszona przez użytkownika.

    Propozycje tylko się zbiera; zespół przegląda je i decyduje, co i kiedy zrobić."""

    class Status(models.TextChoices):
        NEW = "new", "Nowa"
        PLANNED = "planned", "Zaplanowana"
        LATER = "later", "Może później"
        DONE = "done", "Zrealizowana"
        REJECTED = "rejected", "Odrzucona"

    OPEN_STATUSES = [Status.NEW, Status.PLANNED, Status.LATER]

    title = models.CharField("tytuł", max_length=200)
    description = models.TextField(
        "opis", help_text="Co chcesz móc zrobić i dlaczego? Jaki problem to rozwiąże?"
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="ideas", verbose_name="autor"
    )
    status = models.CharField("status", max_length=20, choices=Status.choices, default=Status.NEW)
    response = models.TextField("odpowiedź zespołu", blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="decyzja",
    )
    decided_at = models.DateTimeField("data decyzji", null=True, blank=True)
    supporters = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="supported_ideas", verbose_name="popierający"
    )
    created_at = models.DateTimeField("utworzono", auto_now_add=True)
    updated_at = models.DateTimeField("zmieniono", auto_now=True)

    class Meta:
        verbose_name = "propozycja"
        verbose_name_plural = "propozycje"
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("ideas:idea_detail", args=[self.pk])

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES
