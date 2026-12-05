from unittest.mock import patch

import pytest
from django.contrib import messages
from django.contrib.auth.models import Permission
from django.urls import reverse
from strategy_field.utils import fqn

from hope_payment_gateway.apps.gateway.admin.base import _can_process_instruction
from hope_payment_gateway.apps.gateway.models import AsyncJob, PaymentInstructionState
from hope_payment_gateway.apps.gateway.processors import EmailExportProcessor
from hope_payment_gateway.apps.gateway.registry import DefaultProcessor
from tests.factories.payment import FinancialServiceProviderFactory, PaymentInstructionFactory


@pytest.fixture
def user_with_permissions(user):
    permission = Permission.objects.get(codename="change_paymentinstruction", content_type__app_label="gateway")
    user.user_permissions.add(permission)
    return user


@pytest.mark.django_db
def test_process_button_visibility():
    ready_fsp = FinancialServiceProviderFactory.create(strategy=fqn(EmailExportProcessor))
    default_fsp = FinancialServiceProviderFactory.create(strategy=fqn(DefaultProcessor))

    ready = PaymentInstructionFactory.create(fsp=ready_fsp, status=PaymentInstructionState.READY)
    not_ready = PaymentInstructionFactory.create(fsp=ready_fsp, status=PaymentInstructionState.DRAFT)
    unsupported = PaymentInstructionFactory.create(fsp=default_fsp, status=PaymentInstructionState.READY)

    assert _can_process_instruction(ready) is True
    assert _can_process_instruction(not_ready) is False
    assert _can_process_instruction(unsupported) is False


@pytest.mark.django_db
def test_process_instruction_queues_job_and_shows_message(client, user_with_permissions):
    fsp = FinancialServiceProviderFactory.create(
        strategy=fqn(EmailExportProcessor), configuration={"email": {"to": ["a@example.com"]}}
    )
    instruction = PaymentInstructionFactory.create(fsp=fsp, status=PaymentInstructionState.READY)

    client.force_login(user_with_permissions)
    url = reverse("admin:gateway_paymentinstruction_process_instruction", args=[instruction.pk])
    response = client.get(url)

    assert response.status_code == 302
    assert response.url == reverse("admin:gateway_paymentinstruction_change", args=[instruction.pk])

    job = AsyncJob.objects.get()
    assert job.instruction == instruction

    user_messages = list(response.wsgi_request._messages)
    assert len(user_messages) == 1
    assert user_messages[0].level == messages.SUCCESS
    assert f"Processing scheduled (job #{job.pk})" in str(user_messages[0])


@pytest.mark.django_db
def test_process_instruction_not_found(client, user_with_permissions):
    client.force_login(user_with_permissions)
    url = reverse("admin:gateway_paymentinstruction_process_instruction", args=[999999])
    response = client.get(url)

    assert response.status_code == 302
    assert response.url == reverse("admin:gateway_paymentinstruction_changelist")
    user_messages = list(response.wsgi_request._messages)
    assert user_messages[0].level == messages.ERROR
    assert "not found" in str(user_messages[0]).lower()


@pytest.mark.django_db
def test_process_instruction_not_ready(client, user_with_permissions):
    fsp = FinancialServiceProviderFactory.create(strategy=fqn(EmailExportProcessor))
    instruction = PaymentInstructionFactory.create(fsp=fsp, status=PaymentInstructionState.DRAFT)

    client.force_login(user_with_permissions)
    url = reverse("admin:gateway_paymentinstruction_process_instruction", args=[instruction.pk])
    response = client.get(url)

    assert response.status_code == 302
    assert response.url == reverse("admin:gateway_paymentinstruction_change", args=[instruction.pk])
    user_messages = list(response.wsgi_request._messages)
    assert "must be ready" in str(user_messages[0]).lower()


@pytest.mark.django_db
def test_process_instruction_strategy_without_process(client, user_with_permissions):
    fsp = FinancialServiceProviderFactory.create(strategy=fqn(DefaultProcessor))
    instruction = PaymentInstructionFactory.create(fsp=fsp, status=PaymentInstructionState.READY)

    client.force_login(user_with_permissions)
    url = reverse("admin:gateway_paymentinstruction_process_instruction", args=[instruction.pk])
    response = client.get(url)

    assert response.status_code == 302
    assert response.url == reverse("admin:gateway_paymentinstruction_change", args=[instruction.pk])
    user_messages = list(response.wsgi_request._messages)
    assert "does not support processing" in str(user_messages[0]).lower()


@pytest.mark.django_db
def test_process_instruction_non_async_job_result(client, user_with_permissions):
    fsp = FinancialServiceProviderFactory.create(strategy=fqn(EmailExportProcessor))
    instruction = PaymentInstructionFactory.create(fsp=fsp, status=PaymentInstructionState.READY)

    client.force_login(user_with_permissions)
    url = reverse("admin:gateway_paymentinstruction_process_instruction", args=[instruction.pk])
    with patch.object(EmailExportProcessor, "process", return_value="ok"):
        response = client.get(url)

    assert response.status_code == 302
    user_messages = list(response.wsgi_request._messages)
    assert user_messages[0].level == messages.SUCCESS
    assert str(user_messages[0]) == "Instruction processed"


@pytest.mark.django_db
def test_process_instruction_exception(client, user_with_permissions):
    fsp = FinancialServiceProviderFactory.create(strategy=fqn(EmailExportProcessor))
    instruction = PaymentInstructionFactory.create(fsp=fsp, status=PaymentInstructionState.READY)

    client.force_login(user_with_permissions)
    url = reverse("admin:gateway_paymentinstruction_process_instruction", args=[instruction.pk])
    with patch.object(EmailExportProcessor, "process", side_effect=RuntimeError("boom")):
        response = client.get(url)

    assert response.status_code == 302
    assert response.url == reverse("admin:gateway_paymentinstruction_change", args=[instruction.pk])
    user_messages = list(response.wsgi_request._messages)
    assert user_messages[0].level == messages.ERROR
    assert "boom" in str(user_messages[0])
