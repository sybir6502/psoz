from django import template

register = template.Library()


@register.filter
def duration_h(hours):
    """Godziny → „3 h 20 min” albo „2 dni 5 h”."""
    if hours is None:
        return "—"
    minutes = round(float(hours) * 60)
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 48 * 60:
        h, m = divmod(minutes, 60)
        return f"{h} h {m} min" if m else f"{h} h"
    d, rest = divmod(minutes, 24 * 60)
    return f"{d} dni {round(rest / 60)} h"
