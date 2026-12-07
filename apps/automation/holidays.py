"""Polskie święta ustawowo wolne od pracy (ustawa o dniach wolnych od pracy)."""

import datetime
from functools import lru_cache


def easter_sunday(year):
    """Wielkanoc w kalendarzu gregoriańskim (algorytm Meeusa/Jonesa/Butchera)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return datetime.date(year, month, day + 1)


@lru_cache(maxsize=64)
def polish_holidays(year):
    easter = easter_sunday(year)
    days = {
        datetime.date(year, 1, 1): "Nowy Rok",
        datetime.date(year, 1, 6): "Trzech Króli",
        easter: "Wielkanoc",
        easter + datetime.timedelta(days=1): "Poniedziałek Wielkanocny",
        datetime.date(year, 5, 1): "Święto Pracy",
        datetime.date(year, 5, 3): "Święto Konstytucji 3 Maja",
        easter + datetime.timedelta(days=49): "Zielone Świątki",
        easter + datetime.timedelta(days=60): "Boże Ciało",
        datetime.date(year, 8, 15): "Wniebowzięcie NMP",
        datetime.date(year, 11, 1): "Wszystkich Świętych",
        datetime.date(year, 11, 11): "Święto Niepodległości",
        datetime.date(year, 12, 25): "Boże Narodzenie (pierwszy dzień)",
        datetime.date(year, 12, 26): "Boże Narodzenie (drugi dzień)",
    }
    if year >= 2025:
        days[datetime.date(year, 12, 24)] = "Wigilia"
    return days
