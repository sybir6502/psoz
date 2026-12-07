from django.conf import settings
from django.db import models

from apps.activity.models import EntityLinked


class DocumentLink(EntityLinked):
    """Dokument z Paperless podpięty do obiektu albo zgłoszenia.

    Treść dokumentu zostaje w Paperless; PSOZ trzyma tylko numer, tytuł i datę."""

    class Status(models.TextChoices):
        LINKED = "linked", "Podpięty"
        PENDING = "pending", "Wysyłanie do Paperless"
        FAILED = "failed", "Błąd wysyłania"

    document_id = models.PositiveIntegerField("numer dokumentu w Paperless", null=True, blank=True)
    title = models.CharField("tytuł", max_length=300)
    document_date = models.DateField("data dokumentu", null=True, blank=True)
    status = models.CharField("stan", max_length=10, choices=Status.choices, default=Status.LINKED)
    task_id = models.CharField("zadanie Paperless", max_length=100, blank=True)
    error = models.TextField("błąd", blank=True)
    attachment = models.ForeignKey(
        "activity.Attachment", on_delete=models.SET_NULL, null=True, blank=True, related_name="paperless_links",
        verbose_name="wysłany załącznik",
    )
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta(EntityLinked.Meta):
        verbose_name = "dokument Paperless"
        verbose_name_plural = "dokumenty Paperless"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["content_type", "object_id"], name="paperless_link_entity")]
        constraints = [
            models.UniqueConstraint(
                fields=["content_type", "object_id", "document_id"],
                condition=models.Q(document_id__isnull=False),
                name="paperless_link_unique",
            )
        ]

    def __str__(self):
        return self.title

    @property
    def public_url(self):
        from .client import public_url

        return public_url(self.document_id) if self.document_id else ""
