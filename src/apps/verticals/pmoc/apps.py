from django.apps import AppConfig


class PmocConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.verticals.pmoc"
    label = "vertical_pmoc"
    verbose_name = "Vertical PMOC (Climatização)"

    def ready(self) -> None:
        from apps.verticals.registry import vertical_registry

        from .plugin import PmocVerticalPlugin

        vertical_registry.register(PmocVerticalPlugin())
