from unittest.mock import patch

import pytest
from factories import (
    DeliveryMechanismFactory,
    ExportTemplateFactory,
    FinancialServiceProviderFactory,
    OfficeFactory,
    PaymentInstructionFactory,
    PaymentRecordFactory,
)
from strategy_field.utils import fqn

from hope_payment_gateway.apps.gateway.actions import process_payment_instruction
from hope_payment_gateway.apps.gateway.models import AsyncJob, PaymentInstructionState
from hope_payment_gateway.apps.gateway.processors import EmailExportProcessor, FTPExportProcessor
from hope_payment_gateway.apps.gateway.registry import DefaultProcessor
from hope_payment_gateway.apps.gateway.tasks import email_export_send_task, ftp_export_send_task


@pytest.mark.django_db
def test_process_payment_instruction_executes_strategy():
    fsp = FinancialServiceProviderFactory.create(
        strategy=fqn(EmailExportProcessor), configuration={"email": {"to": ["a@example.com"]}}
    )
    instruction = PaymentInstructionFactory.create(fsp=fsp, status=PaymentInstructionState.READY)
    ExportTemplateFactory.create(
        fsp=fsp,
        delivery_mechanism=instruction.delivery_mechanism,
        office=instruction.office,
        country=instruction.country,
        query="r#{{ obj.record_code }}",
    )
    PaymentRecordFactory.create(parent=instruction, record_code="REC-001")

    with patch("hope_payment_gateway.apps.gateway.processors.EmailMessage"):
        result = process_payment_instruction(instruction.pk)

    instruction.refresh_from_db()
    assert result == str(instruction.pk)
    assert instruction.status == PaymentInstructionState.PROCESSED


@pytest.mark.django_db
def test_process_payment_instruction_raises_for_unsupported_strategy():
    fsp = FinancialServiceProviderFactory.create(strategy=fqn(DefaultProcessor))
    instruction = PaymentInstructionFactory.create(fsp=fsp, status=PaymentInstructionState.READY)

    with pytest.raises(ValueError, match="does not support processing"):
        process_payment_instruction(instruction.pk)


@pytest.mark.django_db
def test_email_and_ftp_export_send_tasks_queue_ready_instructions():
    email_fsp = FinancialServiceProviderFactory.create(
        strategy=fqn(EmailExportProcessor), configuration={"email": {"to": ["a@b.com"]}}
    )
    ftp_fsp = FinancialServiceProviderFactory.create(
        strategy=fqn(FTPExportProcessor), configuration={"ftp": {"host": "h", "username": "u", "password": "p"}}
    )
    dm = DeliveryMechanismFactory.create()
    office = OfficeFactory.create()
    for i, fsp in enumerate((email_fsp, ftp_fsp), start=1):
        ExportTemplateFactory.create(fsp=fsp, delivery_mechanism=dm, office=office, query="r#{{ obj.record_code }}")
        pi = PaymentInstructionFactory.create(
            fsp=fsp, delivery_mechanism=dm, office=office, status=PaymentInstructionState.READY, active=True
        )
        PaymentRecordFactory.create(parent=pi, record_code=f"REC-{i:03d}")

    assert email_export_send_task() == 1
    assert ftp_export_send_task() == 1
    assert AsyncJob.objects.count() == 2
