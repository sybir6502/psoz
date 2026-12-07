"""Import obiektów z pliku CSV (np. wyeksportowanego z Excela).

Kolumny (nagłówek w pierwszym wierszu, separator „;” albo „,”):
- typ        – kod typu obiektu (wymagany),
- nazwa      – wymagana,
- oznaczenie – np. numer inwentarzowy; po nim można wskazać obiekt jako nadrzędny,
- nadrzedny  – oznaczenie obiektu nadrzędnego (istniejącego albo z wcześniejszego wiersza),
- opis,
- pozostałe kolumny – kody atrybutów typu obiektu.

Import jest „wszystko albo nic”: jeden błędny wiersz wycofuje cały plik.
W trybie aktualizacji wiersz z istniejącym oznaczeniem zmienia ten obiekt zamiast tworzyć nowy.
"""

import csv
import io
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Asset, ObjectType

BASE_COLUMNS = {"typ", "nazwa", "oznaczenie", "nadrzedny", "opis"}


@dataclass
class ImportResult:
    created: int = 0
    updated: int = 0
    errors: list = field(default_factory=list)  # (numer wiersza, komunikat)
    dry_run: bool = False

    @property
    def ok(self):
        return not self.errors


class _Rollback(Exception):
    pass


class _Semicolon(csv.excel):
    delimiter = ";"


def read_rows(data):
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1250")  # Excel w polskim Windows
    else:
        text = data
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
    except csv.Error:
        dialect = _Semicolon
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    reader.fieldnames = [(name or "").strip().lower() for name in (reader.fieldnames or [])]
    return reader


def import_assets(data, *, update=False, dry_run=False):
    result = ImportResult(dry_run=dry_run)
    try:
        reader = read_rows(data)
    except Exception as exc:  # noqa: BLE001
        result.errors.append((0, f"Nie można odczytać pliku: {exc}"))
        return result
    if not {"typ", "nazwa"} <= set(reader.fieldnames):
        result.errors.append((1, "Brak wymaganych kolumn „typ” i „nazwa”."))
        return result

    types = {t.code: t for t in ObjectType.objects.prefetch_related("attribute_definitions")}
    try:
        with transaction.atomic():
            for line, row in enumerate(reader, start=2):
                row = {k: (v or "").strip() for k, v in row.items() if k}
                if not any(row.values()):
                    continue
                try:
                    created = _import_row(row, types, update)
                except ValidationError as exc:
                    result.errors.append((line, "; ".join(_messages(exc))))
                    continue
                if created:
                    result.created += 1
                else:
                    result.updated += 1
            if result.errors or dry_run:
                raise _Rollback
    except _Rollback:
        pass
    if result.errors:
        result.created = result.updated = 0
    return result


def _messages(exc):
    if hasattr(exc, "error_dict"):
        return [f"{k}: {' '.join(v)}" if k != "__all__" else " ".join(v) for k, v in exc.message_dict.items()]
    return exc.messages


def _import_row(row, types, update):
    object_type = types.get(row.get("typ", ""))
    if object_type is None:
        raise ValidationError(f"Nieznany typ obiektu „{row.get('typ', '')}”.")
    if not row.get("nazwa"):
        raise ValidationError("Brak nazwy.")

    parent = None
    if row.get("nadrzedny"):
        parent = Asset.objects.filter(code=row["nadrzedny"]).first()
        if parent is None:
            raise ValidationError(f"Nie ma obiektu nadrzędnego o oznaczeniu „{row['nadrzedny']}”.")

    definitions = {d.code for d in object_type.attribute_definitions.all() if d.is_active}
    unknown = [c for c in row if c not in BASE_COLUMNS and c not in definitions and row[c]]
    if unknown:
        raise ValidationError(f"Typ „{object_type.code}” nie ma atrybutów: {', '.join(unknown)}.")

    asset = None
    code = row.get("oznaczenie", "")
    if code:
        asset = Asset.objects.filter(code=code).first()
        if asset is not None and not update:
            raise ValidationError(f"Obiekt o oznaczeniu „{code}” już istnieje.")
        if asset is not None and asset.object_type_id != object_type.pk:
            raise ValidationError(f"Obiekt „{code}” ma inny typ ({asset.object_type.code}).")
    created = asset is None
    if created:
        asset = Asset(object_type=object_type)

    asset.name = row["nazwa"]
    asset.code = code
    asset.parent = parent
    if "opis" in row:
        asset.description = row["opis"]
    attributes = dict(asset.attributes or {})
    for code_ in definitions:
        if code_ in row:
            value = row[code_]
            if value == "":
                attributes.pop(code_, None)
            else:
                attributes[code_] = value.split("|") if _is_multi(object_type, code_) else value
    asset.attributes = attributes
    asset.full_clean()
    asset.save()
    return created


def _is_multi(object_type, code):
    from .attributes import DataType

    return any(d.code == code and d.data_type == DataType.MULTICHOICE for d in object_type.attribute_definitions.all())
