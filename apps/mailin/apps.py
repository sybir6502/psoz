from django.apps import AppConfig


class MailinConfig(AppConfig):
    name = "apps.mailin"
    label = "mailin"
    verbose_name = "Poczta przychodząca"

    def ready(self):
        from . import handlers  # noqa: F401  (rejestracja zadania w kolejce)
