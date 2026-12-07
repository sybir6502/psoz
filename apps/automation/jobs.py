"""Prosta kolejka zadań w bazie danych.

`enqueue()` dodaje zadanie (domyślnie po zatwierdzeniu bieżącej transakcji),
`process_jobs()` wykonuje zaległe. Błąd zadania = ponowienie z rosnącym odstępem,
po wyczerpaniu prób status „błąd” (widoczny w Konfiguracja → Automatyzacja → Kolejka).
"""

import logging
import traceback
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import Job

logger = logging.getLogger(__name__)
HANDLERS = {}


def handler(kind):
    def register(func):
        HANDLERS[kind] = func
        return func

    return register


def enqueue(kind, payload=None, run_at=None, max_attempts=5):
    job = Job(kind=kind, payload=payload or {}, run_at=run_at or timezone.now(), max_attempts=max_attempts)
    # Zadanie zapisujemy razem z transakcją, która je spowodowała: wycofanie operacji
    # wycofuje też zadanie (np. nie wyślemy maila o zgłoszeniu, którego nie ma).
    job.save()
    return job


def _claim(job_id):
    """Atomowo przejmuje zadanie; zwraca False, gdy wziął je już ktoś inny."""
    return (
        Job.objects.filter(pk=job_id, status=Job.Status.PENDING).update(
            status=Job.Status.RUNNING, started_at=timezone.now()
        )
        == 1
    )


def run_job(job):
    func = HANDLERS.get(job.kind)
    try:
        if func is None:
            raise LookupError(f"Nieznany rodzaj zadania: {job.kind}")
        with transaction.atomic():
            func(**job.payload)
    except Exception as exc:  # noqa: BLE001 - każdy błąd zadania obsługujemy tak samo
        job.attempts += 1
        job.last_error = f"{exc}\n\n{traceback.format_exc()}"[-5000:]
        if job.attempts >= job.max_attempts:
            job.status = Job.Status.FAILED
            job.finished_at = timezone.now()
            logger.error("Zadanie %s nie powiodło się definitywnie: %s", job, exc)
        else:
            job.status = Job.Status.PENDING
            job.run_at = timezone.now() + timedelta(minutes=2**job.attempts)
            logger.warning("Zadanie %s nie powiodło się (próba %s): %s", job, job.attempts, exc)
        job.save(update_fields=["attempts", "last_error", "status", "run_at", "finished_at"])
        return False
    job.attempts += 1
    job.status = Job.Status.DONE
    job.finished_at = timezone.now()
    job.save(update_fields=["attempts", "status", "finished_at"])
    return True


def process_jobs(limit=100, now=None):
    """Wykonuje zaległe zadania (także te, które powstały w trakcie). Zwraca liczbę wykonanych."""
    done = 0
    while done < limit:
        now_ = now or timezone.now()
        job = Job.objects.filter(status=Job.Status.PENDING, run_at__lte=now_).order_by("run_at", "pk").first()
        if job is None:
            break
        if not _claim(job.pk):
            continue
        job.refresh_from_db()
        run_job(job)
        done += 1
    return done


def retry(job):
    Job.objects.filter(pk=job.pk, status=Job.Status.FAILED).update(
        status=Job.Status.PENDING, run_at=timezone.now(), attempts=0, last_error=""
    )


def cleanup(days=30):
    cutoff = timezone.now() - timedelta(days=days)
    Job.objects.filter(status=Job.Status.DONE, finished_at__lt=cutoff).delete()


def recover_stuck(minutes=30):
    """Zadania „w trakcie” po awarii workera wracają do kolejki."""
    cutoff = timezone.now() - timedelta(minutes=minutes)
    Job.objects.filter(status=Job.Status.RUNNING, started_at__lt=cutoff).update(status=Job.Status.PENDING)
