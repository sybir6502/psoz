from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.catalog.importer import import_assets


class Command(BaseCommand):
    help = "Importuje obiekty z pliku CSV (opis kolumn w apps/catalog/importer.py)."

    def add_arguments(self, parser):
        parser.add_argument("plik")
        parser.add_argument("--sprawdz", action="store_true", help="Tylko sprawdź, niczego nie zapisuj.")
        parser.add_argument("--aktualizuj", action="store_true", help="Aktualizuj obiekty o istniejącym oznaczeniu.")

    def handle(self, *args, **options):
        path = Path(options["plik"])
        if not path.is_file():
            raise CommandError(f"Nie ma pliku {path}")
        result = import_assets(path.read_bytes(), update=options["aktualizuj"], dry_run=options["sprawdz"])
        for line, message in result.errors:
            self.stderr.write(f"wiersz {line}: {message}")
        if not result.ok:
            raise CommandError("Import przerwany, nic nie zapisano.")
        prefix = "Sprawdzono (nic nie zapisano)" if result.dry_run else "Zaimportowano"
        self.stdout.write(self.style.SUCCESS(f"{prefix}: nowe {result.created}, zaktualizowane {result.updated}."))
