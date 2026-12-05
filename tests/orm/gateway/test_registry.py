import pytest
from factories import (
    CountryFactory,
    DeliveryMechanismFactory,
    FinancialServiceProviderConfigFactory,
    FinancialServiceProviderFactory,
)

from hope_payment_gateway.apps.gateway.registry import DefaultProcessor, _merge_config


def test_merge_config_merges_nested_lists_and_preserves_scalar_items():
    base = {
        "emails": ["a@example.com"],
        "nested": {"tags": ["one", "two"], "keep": True},
    }
    override = {
        "emails": ["A@example.com", "b@example.com"],
        "nested": {"tags": ["two", "three"], "extra": 1},
    }

    merged = _merge_config(base, override)

    assert merged["emails"] == ["a@example.com", "b@example.com"]
    assert merged["nested"] == {"tags": ["one", "two", "three"], "keep": True, "extra": 1}


def test_merge_config_concatenates_nested_lists_with_non_scalar_items():
    base = {"nested": {"items": [{"id": 1}, {"id": 2}]}}
    override = {"nested": {"items": [{"id": 3}]}}

    merged = _merge_config(base, override)

    assert merged["nested"]["items"] == [{"id": 1}, {"id": 2}, {"id": 3}]


def test_merge_config_scalar_to_list_transition_overrides_value():
    base = {"value": "old", "nested": {"field": "x"}}
    override = {"value": ["new1", "new2"], "nested": {"field": ["y"]}}

    merged = _merge_config(base, override)

    assert merged["value"] == ["new1", "new2"]
    assert merged["nested"]["field"] == ["y"]


def test_merge_config_list_to_scalar_transition_overrides_value():
    base = {"value": ["old"], "nested": {"field": ["x", "y"]}}
    override = {"value": "new", "nested": {"field": "z"}}

    merged = _merge_config(base, override)

    assert merged["value"] == "new"
    assert merged["nested"]["field"] == "z"


@pytest.mark.django_db
def test_get_configuration_merges_country_config_into_base():
    fsp = FinancialServiceProviderFactory.create(
        configuration={
            "sender": {"name": "Base", "emails": ["base@example.com"]},
            "retries": 1,
        }
    )
    delivery_mechanism = DeliveryMechanismFactory.create(code="cash_over_the_counter")
    country = CountryFactory.create()
    FinancialServiceProviderConfigFactory.create(
        fsp=fsp,
        delivery_mechanism=delivery_mechanism,
        country=country,
        configuration={
            "sender": {"emails": ["BASE@example.com", "extra@example.com"], "phone": "123"},
            "retries": 2,
        },
    )

    config = DefaultProcessor(fsp).get_configuration(country, delivery_mechanism.code)

    assert config["sender"] == {
        "name": "Base",
        "emails": ["base@example.com", "extra@example.com"],
        "phone": "123",
    }
    assert config["retries"] == 2
    assert config["delivery_mechanism"] == delivery_mechanism.code
    assert config["destination_country"] == country.iso_code2


@pytest.mark.django_db
def test_get_configuration_falls_back_to_base_when_country_config_missing():
    fsp = FinancialServiceProviderFactory.create(configuration={"retries": 1})
    delivery_mechanism = DeliveryMechanismFactory.create(code="cash_over_the_counter")
    country = CountryFactory.create()

    config = DefaultProcessor(fsp).get_configuration(country, delivery_mechanism.code)

    assert config == {"retries": 1}
