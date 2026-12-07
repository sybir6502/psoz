"""Typy danych atrybutów obiektów: walidacja i normalizacja wartości do postaci JSON.

Wartości trzymamy w polu JSON obiektu, kluczem jest `code` definicji atrybutu.
Daty zapisujemy jako tekst ISO 8601, liczby dziesiętne jako tekst (bez utraty precyzji).
"""

import datetime
import decimal

from django.core.exceptions import ValidationError


class DataType:
    TEXT = "text"
    LONGTEXT = "longtext"
    INTEGER = "integer"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    CHOICE = "choice"
    MULTICHOICE = "multichoice"
    ASSET = "asset"
    USER = "user"

    CHOICES = [
        (TEXT, "tekst"),
        (LONGTEXT, "tekst wielowierszowy"),
        (INTEGER, "liczba całkowita"),
        (DECIMAL, "liczba dziesiętna"),
        (BOOLEAN, "tak/nie"),
        (DATE, "data"),
        (DATETIME, "data i godzina"),
        (CHOICE, "wybór z listy"),
        (MULTICHOICE, "wielokrotny wybór z listy"),
        (ASSET, "odwołanie do obiektu"),
        (USER, "odwołanie do użytkownika"),
    ]
    WITH_OPTIONS = {CHOICE, MULTICHOICE}
    NUMERIC = {INTEGER, DECIMAL}


TRUE_VALUES = {True, "true", "1", "tak", "yes", "on", 1}
FALSE_VALUES = {False, "false", "0", "nie", "no", "off", 0}


def _empty(value):
    return value is None or value == "" or value == []


def _to_decimal(value):
    if isinstance(value, float):
        value = repr(value)
    try:
        result = decimal.Decimal(str(value).strip().replace(",", "."))
    except (decimal.InvalidOperation, ValueError):
        raise ValidationError("Podaj liczbę.")
    if not result.is_finite():
        raise ValidationError("Podaj liczbę.")
    return result


def _option_values(definition):
    return [str(option["value"]) for option in (definition.options or [])]


def normalize_value(definition, value):
    """Zwraca wartość gotową do zapisu w JSON albo zgłasza ValidationError.

    Pusta wartość daje None (atrybut nieustawiony).
    """
    if isinstance(value, str):
        value = value.strip()
    if _empty(value):
        return None

    data_type = definition.data_type

    if data_type in (DataType.TEXT, DataType.LONGTEXT):
        value = str(value)
        if data_type == DataType.TEXT and len(value) > 500:
            raise ValidationError("Tekst może mieć najwyżej 500 znaków.")
        result = value

    elif data_type == DataType.INTEGER:
        number = _to_decimal(value)
        if number != number.to_integral_value():
            raise ValidationError("Podaj liczbę całkowitą.")
        result = int(number)

    elif data_type == DataType.DECIMAL:
        result = _to_decimal(value)

    elif data_type == DataType.BOOLEAN:
        key = value.lower() if isinstance(value, str) else value
        if key in TRUE_VALUES:
            result = True
        elif key in FALSE_VALUES:
            result = False
        else:
            raise ValidationError("Podaj tak lub nie.")

    elif data_type == DataType.DATE:
        if isinstance(value, datetime.datetime):
            value = value.date()
        if not isinstance(value, datetime.date):
            try:
                value = datetime.date.fromisoformat(str(value))
            except ValueError:
                raise ValidationError("Podaj datę w formacie RRRR-MM-DD.")
        result = value.isoformat()

    elif data_type == DataType.DATETIME:
        if not isinstance(value, datetime.datetime):
            try:
                value = datetime.datetime.fromisoformat(str(value))
            except ValueError:
                raise ValidationError("Podaj datę i godzinę w formacie RRRR-MM-DD GG:MM.")
        result = value.isoformat()

    elif data_type == DataType.CHOICE:
        value = str(value)
        if value not in _option_values(definition):
            raise ValidationError("Wybierz wartość z listy.")
        result = value

    elif data_type == DataType.MULTICHOICE:
        values = value if isinstance(value, (list, tuple)) else [value]
        values = [str(v) for v in values]
        allowed = _option_values(definition)
        if any(v not in allowed for v in values):
            raise ValidationError("Wybierz wartości z listy.")
        result = [v for v in allowed if v in values]  # kolejność jak w definicji, bez duplikatów

    elif data_type in (DataType.ASSET, DataType.USER):
        result = _reference(data_type, value)

    else:
        raise ValidationError(f"Nieznany typ danych: {data_type}")

    if data_type in DataType.NUMERIC:
        if definition.min_value is not None and result < definition.min_value:
            raise ValidationError(f"Wartość nie może być mniejsza niż {definition.min_value}.")
        if definition.max_value is not None and result > definition.max_value:
            raise ValidationError(f"Wartość nie może być większa niż {definition.max_value}.")
        if data_type == DataType.DECIMAL:
            result = str(result)

    return result


def _reference(data_type, value):
    # Import lokalny, żeby uniknąć cykli przy ładowaniu modeli.
    from django.contrib.auth import get_user_model

    from .models import Asset

    model = Asset if data_type == DataType.ASSET else get_user_model()
    pk = getattr(value, "pk", value)
    try:
        exists = model.objects.filter(pk=pk).exists()
    except (ValueError, ValidationError):
        exists = False
    if not exists:
        raise ValidationError("Wskazany obiekt nie istnieje.")
    return str(pk)


def validate_attributes(object_type, raw):
    """Waliduje wszystkie atrybuty obiektu względem definicji jego typu.

    Zwraca znormalizowany słownik. Klucze bez definicji (np. po usunięciu atrybutu z typu)
    są zachowywane bez zmian, żeby nie tracić danych; definicje nieaktywne nie są wymagane.
    """
    raw = dict(raw or {})
    errors = {}
    result = {}
    definitions = {d.code: d for d in object_type.attribute_definitions.all()}

    for code, value in raw.items():
        definition = definitions.get(code)
        if definition is None or not definition.is_active:
            result[code] = value
            continue
        try:
            normalized = normalize_value(definition, value)
        except ValidationError as exc:
            errors[code] = exc.messages
            continue
        if normalized is not None:
            result[code] = normalized

    for code, definition in definitions.items():
        if definition.is_active and definition.required and code not in result and code not in errors:
            errors[code] = ["To pole jest wymagane."]

    if errors:
        raise ValidationError({"attributes": [f"{code}: {' '.join(msgs)}" for code, msgs in errors.items()]})
    return result
