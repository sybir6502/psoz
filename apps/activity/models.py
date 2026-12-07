"""Komentarze i załączniki przypięte do dowolnego bytu (obiektu, zgłoszenia, a później działania).

Byt wskazuje para (content_type, object_id). Dostęp zawsze wynika z dostępu do bytu
(patrz apps.activity.registry), nigdy z samego komentarza czy pliku.
"""

import uuid

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils import timezone


class EntityQuerySet(models.QuerySet):
    def for_entity(self, entity):
        return self.filter(
            content_type=ContentType.objects.get_for_model(entity, for_concrete_model=False),
            object_id=str(entity.pk),
        )


class EntityLinked(models.Model):
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=64)
    entity = GenericForeignKey("content_type", "object_id")
    is_internal = models.BooleanField(
        "wewnętrzny", default=False, help_text="Niewidoczny dla firm zewnętrznych i osób bez uprawnienia."
    )
    created_at = models.DateTimeField("utworzono", auto_now_add=True)

    objects = EntityQuerySet.as_manager()

    class Meta:
        abstract = True


class Comment(EntityLinked):
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="Puste: wpis dodała reguła automatyczna.",
    )
    body = models.TextField("treść")

    class Meta(EntityLinked.Meta):
        verbose_name = "komentarz"
        verbose_name_plural = "komentarze"
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["content_type", "object_id"], name="activity_comment_entity")]

    def __str__(self):
        return f"{self.author}: {self.body[:50]}"


def attachment_path(instance, filename):
    # Nazwa pliku na dysku jest losowa; oryginalną trzymamy w bazie.
    return f"attachments/{timezone.now():%Y/%m}/{uuid.uuid4().hex}"


class Attachment(EntityLinked):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    file = models.FileField("plik", upload_to=attachment_path)
    original_name = models.CharField("nazwa pliku", max_length=255)
    size = models.PositiveBigIntegerField("rozmiar")
    mime_type = models.CharField("typ", max_length=100, blank=True)
    description = models.CharField("opis", max_length=300, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta(EntityLinked.Meta):
        verbose_name = "załącznik"
        verbose_name_plural = "załączniki"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["content_type", "object_id"], name="activity_attach_entity")]

    def __str__(self):
        return self.original_name
