"""Bezpieczny interpreter warunków w formacie JSONLogic (podzbiór + funkcje dat).

Warunek to dane, nie kod: nie da się nim wykonać niczego poza porównaniami.
Przykład: przegląd po terminie, gdy od daty przeglądu minęło więcej dni niż okres przeglądu:

    {">=": [{"days_since": [{"var": "asset.attributes.ostatni_przeglad"}]},
            {"var": "asset.attributes.okres_przegladu"}]}
"""

import datetime
import decimal

from django.utils import timezone


class LogicError(ValueError):
    pass


def _num(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", "."))
        except ValueError:
            return value
    return value


def _cmp_pair(a, b):
    a, b = _num(a), _num(b)
    if a is None or b is None:
        return None
    if isinstance(a, (int, float)) != isinstance(b, (int, float)):
        return None  # liczba z tekstem: porównanie nie ma sensu
    return a, b


def _compare(op):
    def run(args):
        if len(args) == 3:  # zakres: a < b < c
            return run(args[:2]) and run(args[1:])
        pair = _cmp_pair(*args[:2])
        return False if pair is None else op(*pair)

    return run


def _parse_date(value):
    if isinstance(value, datetime.datetime):
        return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = datetime.datetime.fromisoformat(value)
        except ValueError:
            return None
        return _parse_date(parsed)
    return None


def _days_since(args, now):
    day = _parse_date(args[0] if args else None)
    return None if day is None else (timezone.localtime(now).date() - day).days


def _days_until(args, now):
    day = _parse_date(args[0] if args else None)
    return None if day is None else (day - timezone.localtime(now).date()).days


def _is_empty(value):
    return value is None or value == "" or value == [] or value == {}


def _arith(op):
    def run(args):
        values = [_num(a) for a in args]
        if any(not isinstance(v, (int, float)) for v in values):
            return None
        result = values[0]
        for v in values[1:]:
            result = op(result, v)
        return result

    return run


def _divide(a, b):
    if b == 0:
        raise LogicError("Dzielenie przez zero")
    return a / b


def _in(args):
    needle, haystack = args[0], args[1]
    if isinstance(haystack, str):
        return isinstance(needle, str) and needle in haystack
    if isinstance(haystack, list):
        return needle in haystack or str(needle) in [str(h) for h in haystack]
    return False


def _equal(args):
    a, b = args[0], args[1]
    if a is None or b is None:
        return a is b
    na, nb = _num(a), _num(b)
    if isinstance(na, (int, float)) and isinstance(nb, (int, float)):
        return na == nb  # „3” == 3 == 3.0
    return str(a) == str(b)


SIMPLE_OPS = {
    "==": _equal,
    "!=": lambda a: not SIMPLE_OPS["=="](a),
    "<": _compare(lambda x, y: x < y),
    "<=": _compare(lambda x, y: x <= y),
    ">": _compare(lambda x, y: x > y),
    ">=": _compare(lambda x, y: x >= y),
    "in": _in,
    "empty": lambda a: _is_empty(a[0] if a else None),
    "+": _arith(lambda x, y: x + y),
    "-": _arith(lambda x, y: x - y),
    "*": _arith(lambda x, y: x * y),
    "/": _arith(_divide),
}


def _var(args, data):
    path = args[0] if isinstance(args, list) else args
    default = args[1] if isinstance(args, list) and len(args) > 1 else None
    if path in (None, ""):
        return data
    current = data
    for part in str(path).split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return default
    return current


def evaluate(rule, data, now=None, depth=0):
    if depth > 50:
        raise LogicError("Warunek jest zbyt zagnieżdżony.")
    now = now or timezone.now()
    if isinstance(rule, list):
        return [evaluate(item, data, now, depth + 1) for item in rule]
    if not isinstance(rule, dict) or not rule:
        return rule
    if len(rule) != 1:
        raise LogicError(f"Operacja musi mieć jeden klucz: {list(rule)}")
    op, raw_args = next(iter(rule.items()))
    if op == "var":
        return _var(evaluate(raw_args, data, now, depth + 1), data)
    args = raw_args if isinstance(raw_args, list) else [raw_args]

    # Operatory leniwe (nie liczą wszystkich argumentów).
    if op == "and":
        result = True
        for a in args:
            result = evaluate(a, data, now, depth + 1)
            if not truthy(result):
                return result
        return result
    if op == "or":
        result = False
        for a in args:
            result = evaluate(a, data, now, depth + 1)
            if truthy(result):
                return result
        return result
    if op == "if":
        for i in range(0, len(args) - 1, 2):
            if truthy(evaluate(args[i], data, now, depth + 1)):
                return evaluate(args[i + 1], data, now, depth + 1)
        return evaluate(args[-1], data, now, depth + 1) if len(args) % 2 else None

    values = [evaluate(a, data, now, depth + 1) for a in args]
    if op in ("!", "not"):
        return not truthy(values[0])
    if op == "!!":
        return truthy(values[0])
    if op == "days_since":
        return _days_since(values, now)
    if op == "days_until":
        return _days_until(values, now)
    func = SIMPLE_OPS.get(op)
    if func is None:
        raise LogicError(f"Nieznana operacja: {op}")
    if op in ("==", "!=", "<", "<=", ">", ">=", "in", "/") and len(values) < 2:
        raise LogicError(f"Operacja {op} wymaga dwóch argumentów.")
    if op in ("empty", "+", "-", "*") and not values:
        raise LogicError(f"Operacja {op} wymaga argumentu.")
    return func(values)


def truthy(value):
    if isinstance(value, (list, dict, str)):
        return len(value) > 0
    return bool(value)


def matches(condition, data, now=None):
    """Pusty warunek = zawsze prawda."""
    if not condition:
        return True
    return truthy(evaluate(condition, data, now))


def validate(condition):
    """Sprawdza składnię na pustych danych; zwraca komunikat błędu albo None."""
    try:
        evaluate(condition, {}, timezone.now())
    except LogicError as exc:
        return str(exc)
    except (TypeError, IndexError, KeyError):
        return "Nieprawidłowa struktura warunku."
    return None


# --- warunki z edytora (wiersze) -------------------------------------------------------------

OPERATORS = [
    ("eq", "równa się"),
    ("ne", "różne od"),
    ("lt", "mniejsze niż"),
    ("le", "mniejsze lub równe"),
    ("gt", "większe niż"),
    ("ge", "większe lub równe"),
    ("in", "jedno z (oddziel przecinkami)"),
    ("empty", "jest puste"),
    ("not_empty", "nie jest puste"),
    ("days_since_ge", "minęło dni od daty ≥"),
    ("days_until_le", "zostało dni do daty ≤"),
]
_BINARY = {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}


def _value(raw):
    """Wartość z edytora: liczba, „@pole” (odwołanie do innego pola) albo tekst."""
    raw = (raw or "").strip()
    if raw.startswith("@"):
        return {"var": raw[1:]}
    try:
        number = float(raw.replace(",", "."))
    except ValueError:
        return raw
    return int(number) if number.is_integer() else number


def rows_to_logic(rows, mode="and"):
    parts = []
    for row in rows:
        field, op, raw = row.get("field", "").strip(), row.get("op", ""), row.get("value", "")
        if not field:
            continue
        var = {"var": field}
        if op in _BINARY:
            parts.append({_BINARY[op]: [var, _value(raw)]})
        elif op == "in":
            parts.append({"in": [var, [v.strip() for v in raw.split(",") if v.strip()]]})
        elif op == "empty":
            parts.append({"empty": [var]})
        elif op == "not_empty":
            parts.append({"!": [{"empty": [var]}]})
        elif op == "days_since_ge":
            parts.append({">=": [{"days_since": [var]}, _value(raw)]})
        elif op == "days_until_le":
            parts.append({"<=": [{"days_until": [var]}, _value(raw)]})
    if not parts:
        return {}
    if len(parts) == 1:
        return parts[0]
    return {"or" if mode == "or" else "and": parts}
