import logging
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ObjectDoesNotExist
from strategy_field.registry import Registry

if TYPE_CHECKING:  # pragma: no cover
    from hope_payment_gateway.apps.gateway.models import Country, FinancialServiceProvider

logger = logging.getLogger(__name__)


def _merge_config(base: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    """Merge config values, extending lists and overriding scalars."""
    merged = dict(base)
    for key, value in (override or {}).items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            merged[key] = _merge_config(existing, value)
        elif isinstance(existing, list) and isinstance(value, list):
            combined = [*existing, *value]
            # Dedupe simple scalar values (e.g. email lists) preserving order.
            if all(isinstance(item, (str, int, float, bool)) or item is None for item in combined):
                seen: set[Any] = set()
                deduped: list[Any] = []
                for item in combined:
                    marker = item.lower() if isinstance(item, str) else item
                    if marker in seen:
                        continue
                    seen.add(marker)
                    deduped.append(item)
                merged[key] = deduped
            else:
                merged[key] = combined
        else:
            merged[key] = value
    return merged


class FSPProcessor:
    def __init__(self, fsp: "FinancialServiceProvider") -> None:
        self.fsp = fsp

    def label(self) -> str:
        return self.__class__.__name__  # pragma: no-cover

    def notify(self) -> None:
        pass  # pragma: no-cover

    def get_configuration(self, destination_country: "Country", delivery_mechanism: str) -> dict[str, Any]:
        """Retrieve FSP configuration for a given country and delivery mechanism.

        Falls back to the base FSP configuration if no country-specific config exists.
        Country/delivery-mechanism config enriches the base config: lists are extended,
        nested dicts are merged recursively, and scalar values are overridden.
        """
        payload = dict(self.fsp.configuration or {})
        try:
            config = self.fsp.configs.get(
                country=destination_country,
                delivery_mechanism__code=delivery_mechanism,
            ).configuration
            payload = _merge_config(payload, config)
            payload["delivery_mechanism"] = delivery_mechanism
            payload["destination_country"] = destination_country.iso_code2
        except ObjectDoesNotExist:
            logger.warning(
                "No FSP config found for %s / %s, using base configuration",
                self.fsp,
                destination_country,
            )
        return payload


class DefaultProcessor(FSPProcessor):
    pass


registry = Registry(FSPProcessor)
