from django.apps import AppConfig as BaseAppConfig

from hope_payment_gateway.apps.gateway.registry import export_registry, registry


class AppConfig(BaseAppConfig):
    name = __name__.rpartition(".")[0]
    verbose_name = "Gateway"

    def ready(self) -> None:
        from hope_payment_gateway.apps.gateway.processors import (  # noqa: PLC0415
            EmailExportProcessor,
            FTPExportProcessor,
        )
        from hope_payment_gateway.apps.gateway.registry import DefaultProcessor  # noqa: PLC0415

        registry.register(DefaultProcessor)
        export_registry.register(EmailExportProcessor)
        export_registry.register(FTPExportProcessor)
        import hope_payment_gateway.apps.gateway.conditions  # noqa
        import hope_payment_gateway.apps.gateway.signals  # noqa
