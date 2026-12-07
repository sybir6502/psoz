"""Rozmowa (czat) przy obiekcie lub zgłoszeniu.

Komentarze to formalny zapis w historii; rozmowa służy do szybkiego uzgadniania
(„jestem na miejscu”, „brakuje klucza do szafy”). Dostęp wynika z dostępu do bytu,
tak jak przy komentarzach (apps.activity.registry).
"""

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models

from apps.activity.models import EntityLinked, EntityQuerySet


class Message(EntityLinked):
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    body = models.TextField("treść", max_length=4000)
    mentions = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="+")

    class Meta(EntityLinked.Meta):
        verbose_name = "wiadomość"
        verbose_name_plural = "wiadomości"
        ordering = ["pk"]
        indexes = [models.Index(fields=["content_type", "object_id", "id"], name="chat_message_entity")]

    def __str__(self):
        return f"{self.author}: {self.body[:50]}"


class Member(models.Model):
    """Uczestnik rozmowy: pisał w niej, został wspomniany albo jest stroną zgłoszenia.

    Uczestnicy widzą rozmowę w „Rozmowach” z liczbą nieprzeczytanych wiadomości."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="chat_memberships")
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=64)
    entity = GenericForeignKey("content_type", "object_id")
    last_read_id = models.BigIntegerField("ostatnia przeczytana", default=0)
    muted = models.BooleanField("wyciszona", default=False)
    joined_at = models.DateTimeField(auto_now_add=True)

    objects = EntityQuerySet.as_manager()

    class Meta:
        verbose_name = "uczestnik rozmowy"
        verbose_name_plural = "uczestnicy rozmów"
        constraints = [
            models.UniqueConstraint(fields=["user", "content_type", "object_id"], name="chat_member_unique")
        ]
