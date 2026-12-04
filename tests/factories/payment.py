import factory
from django.utils import timezone
from factory import fuzzy
from hope_payment_gateway.apps.core.grant import Grant
from strategy_field.utils import fqn

from hope_api_auth.models import APILogEntry, APIToken
from hope_payment_gateway.apps.fsp.western_union.handlers import WesternUnionHandler
from hope_payment_gateway.apps.fsp.western_union.models import Corridor, ServiceProviderCode
from hope_payment_gateway.apps.gateway.models import (
    DeliveryMechanism,
    ExportTemplate,
    FinancialServiceProvider,
    FinancialServiceProviderConfig,
    PaymentInstruction,
    PaymentRecord,
    AccountType,
    Office,
    Country,
)
from hope_payment_gateway.apps.gateway.registry import DefaultProcessor

from . import AutoRegisterModelFactory
from .user import SystemFactory, UserFactory


class CorridorFactory(AutoRegisterModelFactory):
    class Meta:
        model = Corridor


class ServiceProviderCodeFactory(AutoRegisterModelFactory):
    class Meta:
        model = ServiceProviderCode


class AccountTypeFactory(AutoRegisterModelFactory):
    key = fuzzy.FuzzyText()
    label = fuzzy.FuzzyText()

    class Meta:
        model = AccountType


class DeliveryMechanismFactory(AutoRegisterModelFactory):
    code = fuzzy.FuzzyText()
    name = fuzzy.FuzzyText()
    account_type = factory.SubFactory(AccountTypeFactory)

    class Meta:
        model = DeliveryMechanism


class FinancialServiceProviderFactory(AutoRegisterModelFactory):
    remote_id = fuzzy.FuzzyText()
    name = fuzzy.FuzzyText()
    vendor_number = fuzzy.FuzzyText()
    strategy = fqn(DefaultProcessor)

    class Meta:
        model = FinancialServiceProvider


class OfficeFactory(AutoRegisterModelFactory):
    class Meta:
        model = Office


class CountryFactory(AutoRegisterModelFactory):
    name = fuzzy.FuzzyText()
    iso_code2 = fuzzy.FuzzyText(length=2)
    iso_code3 = fuzzy.FuzzyText(length=3)
    iso_num = fuzzy.FuzzyText(length=3)

    class Meta:
        model = Country
        django_get_or_create = ("iso_code2",)


class FinancialServiceProviderConfigFactory(AutoRegisterModelFactory):
    key = fuzzy.FuzzyText()
    label = fuzzy.FuzzyText()
    fsp = factory.SubFactory(FinancialServiceProviderFactory)
    office = factory.SubFactory(OfficeFactory)
    country = factory.SubFactory(CountryFactory)
    delivery_mechanism = factory.SubFactory(DeliveryMechanismFactory)

    class Meta:
        model = FinancialServiceProviderConfig


class ExportTemplateFactory(AutoRegisterModelFactory):
    fsp = factory.SubFactory(FinancialServiceProviderFactory)
    delivery_mechanism = factory.SubFactory(DeliveryMechanismFactory)
    strategy = fqn(WesternUnionHandler)
    country = factory.SubFactory(CountryFactory)
    office = factory.SubFactory(OfficeFactory)

    class Meta:
        model = ExportTemplate


class PaymentInstructionFactory(AutoRegisterModelFactory):
    fsp = factory.SubFactory(FinancialServiceProviderFactory)
    system = factory.SubFactory(SystemFactory)
    remote_id = fuzzy.FuzzyText()
    office = factory.SubFactory(OfficeFactory)
    country = factory.SubFactory(CountryFactory)
    delivery_mechanism = factory.SubFactory(DeliveryMechanismFactory)

    class Meta:
        model = PaymentInstruction


class PaymentRecordFactory(AutoRegisterModelFactory):
    remote_id = fuzzy.FuzzyText()
    record_code = fuzzy.FuzzyText()
    parent = factory.SubFactory(PaymentInstructionFactory)

    class Meta:
        model = PaymentRecord


class APITokenFactory(AutoRegisterModelFactory):
    user = factory.SubFactory(UserFactory)
    allowed_ips = ""
    grants = [Grant.API_READ_ONLY]
    valid_from = timezone.now
    valid_to = None
    created = factory.LazyFunction(timezone.now)

    class Meta:
        model = APIToken
        django_get_or_create = ("user",)


class APILogEntryFactory(AutoRegisterModelFactory):
    token = factory.SubFactory(APITokenFactory)
    token_old = factory.SubFactory(APITokenFactory)
    status_code = fuzzy.FuzzyDecimal(200, 599)

    class Meta:
        model = APILogEntry
