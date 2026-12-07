from django.conf import settings
from django.db import models


class InboundMessage(models.Model):
    """Ślad każdej przetworzonej wiadomości ze skrzynki PSOZ (także odrzuconych)."""

    class Result(models.TextChoices):
        COMMENT = "comment", "Komentarz do zgłoszenia"
        TICKET = "ticket", "Nowe zgłoszenie"
        IGNORED = "ignored", "Pominięta (automatyczna)"
        REJECTED = "rejected", "Odrzucona"
        ERROR = "error", "Błąd"

    message_id = models.CharField("Message-ID", max_length=500, unique=True)
    from_address = models.CharField("nadawca", max_length=300)
    subject = models.CharField("temat", max_length=500, blank=True)
    result = models.CharField("wynik", max_length=10, choices=Result.choices)
    note = models.TextField("uwagi", blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    ticket = models.ForeignKey("tickets.Ticket", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    received_at = models.DateTimeField("przetworzono", auto_now_add=True)

    class Meta:
        verbose_name = "wiadomość przychodząca"
        verbose_name_plural = "wiadomości przychodzące"
        ordering = ["-received_at"]

    def __str__(self):
        return f"{self.from_address}: {self.subject}"
