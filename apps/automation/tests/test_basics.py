import datetime
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, TestCase

from apps.automation import logic
from apps.automation.business_time import WorkingTime
from apps.automation.engine import next_run
from apps.automation.holidays import easter_sunday, polish_holidays
from apps.automation.jobs import enqueue, handler, process_jobs, retry
from apps.automation.models import BusinessCalendar, Holiday, Job, Rule

WAW = ZoneInfo("Europe/Warsaw")


def at(*args):
    return datetime.datetime(*args, tzinfo=WAW)


class LogicTests(SimpleTestCase):
    NOW = at(2026, 12, 7, 10, 0)
    DATA = {
        "asset": {"attributes": {"ostatni_przeglad": "2026-06-01", "okres_przegladu": 180, "moc": "7.1", "stan": "ok"}},
        "ticket": {"priority": 3, "state": "nowe", "assigned": False},
    }

    def check(self, rule):
        return logic.matches(rule, self.DATA, self.NOW)

    def test_comparisons_and_numeric_strings(self):
        self.assertTrue(self.check({">": [{"var": "asset.attributes.moc"}, 7]}))
        self.assertTrue(self.check({"==": [{"var": "ticket.priority"}, "3"]}))
        self.assertFalse(self.check({"<": [{"var": "asset.attributes.stan"}, 5]}))  # tekst z liczbą: fałsz, nie wyjątek
        self.assertFalse(self.check({">": [{"var": "asset.attributes.brak"}, 1]}))  # brak wartości: fałsz

    def test_dates(self):
        self.assertEqual(logic.evaluate({"days_since": [{"var": "asset.attributes.ostatni_przeglad"}]}, self.DATA, self.NOW), 189)
        overdue = {">=": [{"days_since": [{"var": "asset.attributes.ostatni_przeglad"}]}, {"var": "asset.attributes.okres_przegladu"}]}
        self.assertTrue(self.check(overdue))
        self.assertEqual(logic.evaluate({"days_until": ["2026-12-10"]}, {}, self.NOW), 3)

    def test_boolean_logic(self):
        self.assertTrue(self.check({"and": [{"==": [{"var": "ticket.state"}, "nowe"]}, {"!": [{"var": "ticket.assigned"}]}]}))
        self.assertTrue(self.check({"or": [False, {"in": [{"var": "ticket.state"}, ["nowe", "w_realizacji"]]}]}))
        self.assertTrue(self.check({}))  # pusty warunek = zawsze

    def test_invalid_conditions(self):
        self.assertIsNotNone(logic.validate({"exec": ["rm -rf /"]}))
        self.assertIsNotNone(logic.validate({"==": [1, 2], "!=": [1, 2]}))
        self.assertIsNone(logic.validate({"==": [{"var": "x"}, 1]}))

    def test_rows_to_logic(self):
        rows = [
            {"field": "asset.attributes.ostatni_przeglad", "op": "days_since_ge", "value": "@asset.attributes.okres_przegladu"},
            {"field": "asset.attributes.stan", "op": "in", "value": "ok, awaria"},
            {"field": "", "op": "eq", "value": "pomijany"},
        ]
        rule = logic.rows_to_logic(rows)
        self.assertEqual(len(rule["and"]), 2)
        self.assertTrue(self.check(rule))
        self.assertEqual(logic.rows_to_logic([]), {})


class CalendarTests(TestCase):
    def setUp(self):
        self.calendar = BusinessCalendar.objects.create(
            name="Test", hours={str(d): ["08:00", "16:00"] for d in range(5)}
        )

    def test_easter_and_holidays(self):
        self.assertEqual(easter_sunday(2026), datetime.date(2026, 4, 5))
        self.assertEqual(easter_sunday(2027), datetime.date(2027, 3, 28))
        days = polish_holidays(2026)
        self.assertIn(datetime.date(2026, 6, 4), days)  # Boże Ciało
        self.assertIn(datetime.date(2026, 12, 24), days)  # Wigilia (od 2025)
        self.assertNotIn(datetime.date(2024, 12, 24), polish_holidays(2024))

    def test_business_minutes(self):
        wt = WorkingTime(self.calendar)
        # piątek 15:00 → poniedziałek 9:00 = 1 h w piątek + 1 h w poniedziałek
        self.assertEqual(wt.minutes_between(at(2026, 12, 4, 15, 0), at(2026, 12, 7, 9, 0)), 120)
        # przed pracą i po pracy tego samego dnia
        self.assertEqual(wt.minutes_between(at(2026, 12, 7, 6, 0), at(2026, 12, 7, 20, 0)), 480)
        # Święto Niepodległości (środa 11.11.2026) się nie liczy
        self.assertEqual(wt.minutes_between(at(2026, 11, 10, 15, 0), at(2026, 11, 12, 9, 0)), 120)

    def test_extra_holiday(self):
        Holiday.objects.create(calendar=self.calendar, date=datetime.date(2026, 12, 7), name="Inwentaryzacja")
        wt = WorkingTime(self.calendar)
        self.assertEqual(wt.minutes_between(at(2026, 12, 7, 8, 0), at(2026, 12, 7, 16, 0)), 0)


class ScheduleTests(SimpleTestCase):
    def test_next_run(self):
        daily = Rule(trigger="schedule", frequency="daily", at_time=datetime.time(6, 0))
        self.assertEqual(next_run(daily, at(2026, 12, 7, 5, 0)), at(2026, 12, 7, 6, 0))
        self.assertEqual(next_run(daily, at(2026, 12, 7, 6, 0)), at(2026, 12, 8, 6, 0))
        weekly = Rule(trigger="schedule", frequency="weekly", at_time=datetime.time(7, 30), weekday=4)
        self.assertEqual(next_run(weekly, at(2026, 12, 7, 12, 0)), at(2026, 12, 11, 7, 30))
        hourly = Rule(trigger="schedule", frequency="hourly", at_time=datetime.time(0, 15))
        self.assertEqual(next_run(hourly, at(2026, 12, 7, 12, 20)), at(2026, 12, 7, 13, 15))
        # przejście na czas letni (29.03.2026): 6:00 czasu lokalnego, nie 7:00
        self.assertEqual(next_run(daily, at(2026, 3, 28, 12, 0)).astimezone(WAW).hour, 6)


CALLS = []


@handler("test_ok")
def _ok(value):
    CALLS.append(value)


@handler("test_fail")
def _fail():
    raise RuntimeError("awaria")


class JobQueueTests(TestCase):
    def setUp(self):
        CALLS.clear()

    def test_runs_jobs_in_order(self):
        enqueue("test_ok", {"value": 1})
        enqueue("test_ok", {"value": 2})
        self.assertEqual(process_jobs(), 2)
        self.assertEqual(CALLS, [1, 2])
        self.assertEqual(Job.objects.filter(status=Job.Status.DONE).count(), 2)

    def test_future_jobs_wait(self):
        enqueue("test_ok", {"value": 1}, run_at=at(2099, 1, 1, 0, 0))
        self.assertEqual(process_jobs(), 0)

    def test_retry_with_backoff_then_failed(self):
        job = enqueue("test_fail", max_attempts=2)
        with self.assertLogs("apps.automation", "WARNING"):
            process_jobs()
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts), (Job.Status.PENDING, 1))
        with self.assertLogs("apps.automation", "ERROR"):
            process_jobs(now=job.run_at)
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.FAILED)
        self.assertIn("awaria", job.last_error)
        retry(job)
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts), (Job.Status.PENDING, 0))

    def test_unknown_kind_fails(self):
        enqueue("nie_ma_takiego", max_attempts=1)
        with self.assertLogs("apps.automation", "ERROR"):
            process_jobs()
        self.assertEqual(Job.objects.get().status, Job.Status.FAILED)
