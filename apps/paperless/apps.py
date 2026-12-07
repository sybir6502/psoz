from django.apps import AppConfig


class PaperlessConfig(AppConfig):
    name = "apps.paperless"
    label = "paperless"
    verbose_name = "Dokumenty (Paperless-ngx)"

    def ready(self):
        from . import handlers  # noqa: F401  (rejestracja zadań w kolejce)
