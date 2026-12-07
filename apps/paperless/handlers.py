"""Zadania w tle: wysłanie załącznika do Paperless i oczekiwanie na jego przetworzenie (OCR)."""

import datetime

from django.utils import timezone

from apps.automation.jobs import enqueue, handler

from . import client as paperless
from . import services
from .models import DocumentLink

CHECK_EVERY = datetime.timedelta(seconds=30)
MAX_CHECKS = 240  # ok. 2 godziny


def _fail(record, message):
    record.status = DocumentLink.Status.FAILED
    record.error = message[:2000]
    record.save(update_fields=["status", "error"])


@handler("paperless_upload")
def upload(link_id):
    record = DocumentLink.objects.filter(pk=link_id, status=DocumentLink.Status.PENDING).first()
    if record is None:
        return
    if record.attachment is None:
        _fail(record, "Załącznik został usunięty przed wysłaniem.")
        return
    attachment = record.attachment
    try:
        with attachment.file.open("rb") as fileobj:
            task_id = paperless.get_client().upload(
                fileobj, attachment.original_name, title=record.title, tags=services.tags()
            )
    except paperless.PaperlessError as exc:
        if not exc.retry:
            _fail(record, str(exc))
            return
        record.error = f"Ostatnia próba: {exc}"
        record.save(update_fields=["error"])
        raise  # błąd przejściowy: kolejka ponowi zadanie później
    record.task_id = task_id
    record.save(update_fields=["task_id"])
    enqueue("paperless_check", {"link_id": record.pk, "check": 1}, run_at=timezone.now() + CHECK_EVERY)


@handler("paperless_check")
def check(link_id, check=1):
    record = DocumentLink.objects.filter(pk=link_id, status=DocumentLink.Status.PENDING).first()
    if record is None or not record.task_id:
        return
    client = paperless.get_client()
    state = client.task(record.task_id)
    if state["status"] == "SUCCESS" and state["document_id"]:
        doc = client.document(state["document_id"])
        duplicate = (
            DocumentLink.objects.for_entity(record.entity).filter(document_id=doc["id"]).exclude(pk=record.pk).exists()
        )
        if duplicate:
            record.delete()
            return
        record.document_id = doc["id"]
        record.title = doc["title"][:300]
        record.document_date = services._date(doc["created"])
        record.status = DocumentLink.Status.LINKED
        record.error = ""
        record.save()
    elif state["status"] in ("FAILURE", "REVOKED"):
        _fail(record, state["message"] or "Paperless nie przyjął pliku.")
    elif check >= MAX_CHECKS:
        _fail(record, "Paperless nie przetworzył pliku w rozsądnym czasie.")
    else:
        enqueue("paperless_check", {"link_id": record.pk, "check": check + 1}, run_at=timezone.now() + CHECK_EVERY)
