from django.apps import AppConfig


class AutomationConfig(AppConfig):
    name = "apps.automation"
    label = "automation"
    verbose_name = "Automatyzacja"

    def ready(self):
        from . import events, handlers  # noqa: F401  rejestracja obsługi zadań i sygnałów

        events.connect()
