import logging
import signal
import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from django.conf import settings

from apps.automation import engine, jobs
from apps.mailin.services import is_configured as mail_enabled

logger = logging.getLogger("apps.automation.worker")


class Command(BaseCommand):
    help = (
        "Worker zadań w tle: wysyłka e-maili, poczta przychodząca, reguły według harmonogramu, liczniki SLA, reguły po zdarzeniach. "
        "Uruchom jeden proces na stałe (np. kontener „worker”) albo z crona z opcją --raz."
    )

    def add_arguments(self, parser):
        parser.add_argument("--raz", action="store_true", help="Jeden przebieg i koniec (np. z crona co minutę).")
        parser.add_argument("--co", type=int, default=5, help="Odstęp między przebiegami w sekundach.")

    def handle(self, *args, **options):
        self.stop = False
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        jobs.recover_stuck()
        last_timers = None
        last_cleanup = None
        last_mail = None
        self.stdout.write("Worker PSOZ uruchomiony.")
        while not self.stop:
            close_old_connections()
            now = timezone.now()
            try:
                engine.schedule_due(now)
                if last_timers is None or now - last_timers >= timedelta(minutes=1):
                    jobs.enqueue("run_timers", max_attempts=1)
                    last_timers = now
                if mail_enabled() and (last_mail is None or now - last_mail >= timedelta(minutes=settings.PSOZ_IMAP_INTERVAL)):
                    if not jobs.Job.objects.filter(kind="fetch_mail", status__in=["pending", "running"]).exists():
                        jobs.enqueue("fetch_mail", max_attempts=1)
                    last_mail = now
                if last_cleanup is None or now - last_cleanup >= timedelta(days=1):
                    jobs.cleanup()
                    last_cleanup = now
                jobs.process_jobs()
            except Exception:  # noqa: BLE001 - worker nie może paść przez jeden błąd
                logger.exception("Błąd w pętli workera")
            if options["raz"]:
                break
            for _ in range(options["co"] * 10):
                if self.stop:
                    break
                time.sleep(0.1)
        self.stdout.write("Worker PSOZ zatrzymany.")

    def _stop(self, *args):
        self.stop = True
