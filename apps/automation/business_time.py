"""Liczenie czasu roboczego według kalendarza (godziny pracy, święta, dni wolne)."""

import datetime

from django.utils import timezone

from .holidays import polish_holidays

MAX_DAYS = 400


class WorkingTime:
    def __init__(self, calendar):
        self.hours = {}
        for key, (start, end) in (calendar.hours or {}).items():
            self.hours[int(key)] = (
                datetime.datetime.strptime(start, "%H:%M").time(),
                datetime.datetime.strptime(end, "%H:%M").time(),
            )
        self.polish = calendar.polish_holidays
        self.extra = set(calendar.holidays.values_list("date", flat=True)) if calendar.pk else set()

    def is_holiday(self, day):
        return day in self.extra or (self.polish and day in polish_holidays(day.year))

    def window(self, day):
        """Godziny pracy w danym dniu jako (początek, koniec) z strefą czasową albo None."""
        if self.is_holiday(day) or day.weekday() not in self.hours:
            return None
        start, end = self.hours[day.weekday()]
        tz = timezone.get_current_timezone()
        return (
            timezone.make_aware(datetime.datetime.combine(day, start), tz),
            timezone.make_aware(datetime.datetime.combine(day, end), tz),
        )

    def minutes_between(self, start, end):
        """Minuty robocze między dwiema chwilami."""
        if end <= start:
            return 0
        tz = timezone.get_current_timezone()
        day = timezone.localtime(start, tz).date()
        last = timezone.localtime(end, tz).date()
        total = 0.0
        for _ in range(MAX_DAYS):
            window = self.window(day)
            if window:
                lo, hi = max(start, window[0]), min(end, window[1])
                if hi > lo:
                    total += (hi - lo).total_seconds() / 60
            if day >= last:
                break
            day += datetime.timedelta(days=1)
        return int(total)


def elapsed_minutes(start, end, calendar=None):
    """Minuty między chwilami: robocze (z kalendarzem) albo zwykłe (bez)."""
    if calendar is None:
        return max(0, int((end - start).total_seconds() // 60))
    return WorkingTime(calendar).minutes_between(start, end)
