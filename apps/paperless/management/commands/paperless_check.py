from django.core.management.base import BaseCommand, CommandError

from apps.paperless.client import PaperlessError, get_client


class Command(BaseCommand):
    help = "Sprawdza połączenie z Paperless-ngx (adres i token z konfiguracji)."

    def handle(self, *args, **options):
        try:
            docs = get_client().search("", page_size=3)
        except PaperlessError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS("Połączenie z Paperless działa."))
        for d in docs:
            self.stdout.write(f"  #{d['id']} {d['created']} {d['title']}")
