from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import models


class AuditEvent(models.Model):
    """Wpis dziennika: kto, kiedy, co zrobił. Tylko dopisywanie, bez edycji."""

    class Action(models.TextChoices):
        CREATE = "create", "utworzenie"
        UPDATE = "update", "zmiana"
        DELETE = "delete", "usunięcie"
        LOGIN = "login", "logowanie"
        LOGIN_FAILED = "login_failed", "nieudane logowanie"
        LOGOUT = "logout", "wylogowanie"
        PASSWORD_CHANGE = "password_change", "zmiana hasła"
        PASSWORD_RESET = "password_reset", "reset hasła"

    timestamp = models.DateTimeField("czas", auto_now_add=True, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="użytkownik",
    )
    actor_name = models.CharField("użytkownik (nazwa)", max_length=150, blank=True)
    action = models.CharField("akcja", max_length=20, choices=Action.choices)
    content_type = models.ForeignKey(
        ContentType, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="rodzaj bytu"
    )
    object_id = models.CharField("identyfikator bytu", max_length=64, blank=True, db_index=True)
    object_repr = models.CharField("byt", max_length=300, blank=True)
    changes = models.JSONField("zmiany", default=dict, blank=True)
    ip_address = models.GenericIPAddressField("adres IP", null=True, blank=True)

    class Meta:
        verbose_name = "zdarzenie"
        verbose_name_plural = "dziennik zdarzeń"
        ordering = ["-timestamp", "-id"]
        indexes = [models.Index(fields=["content_type", "object_id"])]

    def __str__(self):
        return f"{self.timestamp:%Y-%m-%d %H:%M} {self.actor_name} {self.get_action_display()} {self.object_repr}"
