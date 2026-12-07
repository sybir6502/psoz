"""Kody QR na etykiety obiektów.

Kod prowadzi pod stały, krótki adres /q/<id>, który przekierowuje do karty obiektu.
Dzięki temu etykiety nie przestaną działać, gdy zmienią się adresy stron w PSOZ.
Grafikę tworzy biblioteka segno (czysty Python); bez niej etykiety pokazują sam adres.
"""

import io

from django.conf import settings
from django.urls import reverse


def asset_url(asset):
    return settings.PSOZ_BASE_URL.rstrip("/") + reverse("asset_qr_redirect", args=[asset.pk.hex])


def available():
    try:
        import segno  # noqa: F401
    except ImportError:
        return False
    return True


def svg(data, scale=4):
    """Kod QR jako znacznik <svg> albo None, gdy biblioteki nie ma."""
    try:
        import segno
    except ImportError:
        return None
    buffer = io.BytesIO()
    segno.make(data, error="m", micro=False).save(
        buffer, kind="svg", scale=scale, border=2, xmldecl=False, svgclass="qr", lineclass=None
    )
    return buffer.getvalue().decode("utf-8")
