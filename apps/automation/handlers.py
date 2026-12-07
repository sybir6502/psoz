"""Obsługa rodzajów zadań w kolejce."""

from .jobs import handler


@handler("send_email")
def send_email(to, subject, body):
    from apps.notifications.services import send_email as send

    send(to, subject, body)


@handler("run_rule")
def run_rule(rule_id, reason=""):
    from . import engine
    from .models import Rule

    rule = Rule.objects.filter(pk=rule_id, is_active=True).first()
    if rule is not None:
        run = engine.run_rule(rule, reason=reason)
        if run.error:
            raise RuntimeError(run.error)


@handler("run_timers")
def run_timers():
    from . import engine

    engine.run_timers()


@handler("rule_event")
def rule_event(event, model, pk, depth=0):
    from . import engine

    engine.run_event(event, model, pk, depth=depth)
