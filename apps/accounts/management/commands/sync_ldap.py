from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.accounts.ldap import DirectoryClient, DirectoryError, sync_user
from apps.accounts.models import User


class Command(BaseCommand):
    help = (
        "Odświeża dane i grupy użytkowników AD oraz dezaktywuje konta usunięte "
        "lub wyłączone w AD. Uruchamiaj cyklicznie (np. co noc)."
    )

    def handle(self, *args, **options):
        client = DirectoryClient()
        if not client.enabled:
            raise CommandError("Integracja z AD nie jest skonfigurowana (PSOZ_LDAP_SERVER_URI).")
        try:
            conn = client.service_connection()
        except DirectoryError as exc:
            raise CommandError(str(exc)) from exc

        updated = deactivated = 0
        try:
            for user in User.objects.filter(source=User.Source.LDAP):
                found = client.find_user(conn, user.username)
                if found is None:
                    if user.is_active:
                        user.is_active = False
                        user.last_directory_sync = timezone.now()
                        user.save(update_fields=["is_active", "last_directory_sync"])
                        deactivated += 1
                    continue
                user_dn, attributes = found
                was_active = user.is_active
                synced = sync_user(user.username, user_dn, attributes, client.user_groups(conn, user_dn))
                updated += 1
                if was_active and synced is not None and not synced.is_active:
                    deactivated += 1
        finally:
            conn.unbind()

        self.stdout.write(self.style.SUCCESS(f"Zaktualizowano: {updated}, dezaktywowano: {deactivated}."))
