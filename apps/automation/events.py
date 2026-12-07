"""Zdarzenia dla reguł („po zdarzeniu”) i ochrona przed pętlami reguł."""

import contextvars
import logging

from django.db.models.signals import post_save

logger = logging.getLogger(__name__)

# Głębokość łańcucha: zdarzenie wywołane przez akcję reguły ma głębokość o 1 większą.
# Powyżej limitu zdarzenia są ignorowane (np. reguła, która sama siebie wyzwala).
MAX_DEPTH = 3
current_depth = contextvars.ContextVar("psoz_rule_depth", default=0)


def emit(event, obj):
    from .jobs import enqueue
    from .models import Rule

    depth = current_depth.get()
    if depth >= MAX_DEPTH:
        logger.warning("Pominięto zdarzenie %s dla %s: osiągnięto limit łańcucha reguł.", event, obj)
        return
    if not Rule.objects.filter(is_active=True, trigger=Rule.Trigger.EVENT, event=event).exists():
        return
    enqueue("rule_event", {"event": event, "model": obj._meta.label, "pk": str(obj.pk), "depth": depth})


def _asset_saved(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    emit("asset.created" if created else "asset.updated", instance)


def connect():
    from apps.catalog.models import Asset

    post_save.connect(_asset_saved, sender=Asset, dispatch_uid="psoz-automation-asset-saved")
