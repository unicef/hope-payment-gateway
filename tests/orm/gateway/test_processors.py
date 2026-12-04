from unittest.mock import patch

import pytest
from factories import (
    CountryFactory,
    DeliveryMechanismFactory,
    ExportTemplateFactory,
    FinancialServiceProviderFactory,
    OfficeFactory,
    PaymentInstructionFactory,
    PaymentRecordFactory,
)
from strategy_field.utils import fqn

from hope_payment_gateway.apps.gateway.export import process_export
from hope_payment_gateway.apps.gateway.models import AsyncJob, PaymentInstructionState
from hope_payment_gateway.apps.gateway.processors import (
    EmailExportProcessor,
    FTPExportProcessor,
    get_export_processor,
)
from hope_payment_gateway.apps.gateway.registry import DefaultProcessor
from hope_payment_gateway.libs.ftp_export import FTPExportConfiguration


def _instruction_with_template(**kwargs):
    fsp_configuration = kwargs.pop("fsp_configuration", None)
    payload = kwargs.pop("payload", None)
    fsp_strategy = kwargs.pop("fsp_strategy", None)
    record_code = kwargs.pop("record_code", "REC-001")
    fsp = FinancialServiceProviderFactory.create(
        configuration=fsp_configuration,
        **({"strategy": fqn(fsp_strategy)} if fsp_strategy else {}),
    )
    delivery_mechanism = DeliveryMechanismFactory.create()
    office = OfficeFactory.create()
    country = CountryFactory.create()
    template = ExportTemplateFactory.create(
        fsp=fsp,
        delivery_mechanism=delivery_mechanism,
        office=office,
        country=country,
        query="Record#{{ obj.record_code }}",
        **kwargs,
    )
    instruction = PaymentInstructionFactory.create(
        fsp=fsp,
        delivery_mechanism=delivery_mechanism,
        office=office,
        country=country,
        payload=payload or {},
        status=PaymentInstructionState.READY,
    )
    PaymentRecordFactory.create(parent=instruction, record_code=record_code)
    return instruction, template


@pytest.mark.django_db
def test_email_export_processor_sends_attachment():
    instruction, template = _instruction_with_template()
    with patch("hope_payment_gateway.apps.gateway.processors.EmailMessage") as message_cls:
        export_file = process_export(instruction, to="user@example.com")

    assert export_file.filename.startswith("payment_instruction_")
    assert export_file.filename.endswith(".csv")
    assert "Record" in export_file.content
    assert "REC-001" in export_file.content
    message_cls.return_value.attach.assert_called_once_with(export_file.filename, export_file.content, "text/csv")
    assert message_cls.call_args.kwargs["to"] == ["user@example.com"]
    message_cls.return_value.send.assert_called_once()


@pytest.mark.django_db
def test_email_export_processor_merges_payload_and_config_recipients():
    instruction, template = _instruction_with_template(
        fsp_configuration={"email": {"to": ["domenico@example.com", "macioce@example.com"]}},
        payload={"to": ["stefano@example.com", "nikola@example.com"]},
    )

    with patch("hope_payment_gateway.apps.gateway.processors.EmailMessage") as message_cls:
        EmailExportProcessor(instruction.fsp).export(instruction)

    assert message_cls.call_args.kwargs["to"] == [
        "stefano@example.com",
        "nikola@example.com",
        "domenico@example.com",
        "macioce@example.com",
    ]


@pytest.mark.django_db
def test_email_export_processor_explicit_to_overrides_merge():
    instruction, template = _instruction_with_template(
        fsp_configuration={"email": {"to": ["config@example.com"]}},
        payload={"to": ["payload@example.com"]},
    )

    with patch("hope_payment_gateway.apps.gateway.processors.EmailMessage") as message_cls:
        EmailExportProcessor(instruction.fsp).export(instruction, to="explicit@example.com")

    assert message_cls.call_args.kwargs["to"] == ["explicit@example.com"]


@pytest.mark.django_db
def test_email_export_processor_uses_payload_email_dict_and_merges_cc_bcc():
    instruction, template = _instruction_with_template(
        fsp_configuration={
            "email": {
                "to": ["config-to@example.com"],
                "cc": ["config-cc@example.com"],
                "bcc": ["config-bcc@example.com"],
                "subject": "Config subject",
                "from_email": "config@example.com",
            }
        },
        payload={
            "email": {
                "to": ["payload-to@example.com"],
                "cc": ["payload-cc@example.com"],
                "bcc": ["payload-bcc@example.com"],
                "subject": "Payload subject",
                "body": "Payload body",
                "from_email": "payload@example.com",
            }
        },
    )

    with patch("hope_payment_gateway.apps.gateway.processors.EmailMessage") as message_cls:
        EmailExportProcessor(instruction.fsp).export(instruction)

    kwargs = message_cls.call_args.kwargs
    assert kwargs["to"] == ["payload-to@example.com", "config-to@example.com"]
    assert kwargs["cc"] == ["payload-cc@example.com", "config-cc@example.com"]
    assert kwargs["bcc"] == ["payload-bcc@example.com", "config-bcc@example.com"]
    assert kwargs["subject"] == "Payload subject"
    assert kwargs["body"] == "Payload body"
    assert kwargs["from_email"] == "payload@example.com"


@pytest.mark.django_db
def test_email_export_processor_requires_recipient(settings):
    settings.DEFAULT_FROM_EMAIL = "test@example.com"
    instruction, template = _instruction_with_template()

    with pytest.raises(ValueError, match="No email recipient configured"):
        EmailExportProcessor(instruction.fsp).export(instruction)


@pytest.mark.django_db
def test_ftp_export_processor_uploads_file():
    instruction, template = _instruction_with_template(
        fsp_configuration={
            "ftp": {
                "host": "ftp.example.com",
                "port": 2222,
                "username": "ftp-user",
                "password": "ftp-pass",
                "path": "/uploads",
            }
        },
    )

    with patch("hope_payment_gateway.apps.gateway.processors.FTPExportClient") as client_cls:
        export_file = FTPExportProcessor(instruction.fsp).export(instruction)

    expected_configuration = FTPExportConfiguration(
        host="ftp.example.com",
        username="ftp-user",
        password="ftp-pass",
        port=2222,
        protocol="sftp",
        path="/uploads",
    )
    client_cls.assert_called_once_with(expected_configuration)
    client_cls.return_value.upload.assert_called_once_with(
        export_file.filename, export_file.content, remote_folder="/uploads"
    )
    client_cls.return_value.disconnect.assert_called_once()


@pytest.mark.django_db
def test_ftp_export_processor_requires_host():
    instruction, template = _instruction_with_template()

    with pytest.raises(ValueError, match="No FTP host configured"):
        FTPExportProcessor(instruction.fsp).export(instruction)


@pytest.mark.django_db
def test_get_export_processor_defaults_to_email():
    instruction, template = _instruction_with_template(fsp_strategy=DefaultProcessor)

    processor = get_export_processor(instruction)

    assert isinstance(processor, EmailExportProcessor)
    assert processor.fsp == instruction.fsp


@pytest.mark.django_db
def test_get_export_processor_returns_fsp_strategy():
    instruction, template = _instruction_with_template(fsp_strategy=FTPExportProcessor)

    processor = get_export_processor(instruction)

    assert isinstance(processor, FTPExportProcessor)


@pytest.mark.django_db
def test_execute_marks_instruction_processed():
    instruction, template = _instruction_with_template(
        fsp_configuration={"email": {"to": ["a@example.com"]}},
    )

    with patch("hope_payment_gateway.apps.gateway.processors.EmailMessage"):
        result = EmailExportProcessor(instruction.fsp).execute(instruction)

    instruction.refresh_from_db()
    assert instruction.status == PaymentInstructionState.PROCESSED
    assert result.filename.endswith(".csv")


@pytest.mark.django_db
def test_process_queues_async_job():
    instruction, template = _instruction_with_template(fsp_strategy=EmailExportProcessor)

    job = instruction.fsp.strategy.process(instruction)

    assert isinstance(job, AsyncJob)
    assert job.instruction == instruction
    assert job.config == {"payment_instruction_id": instruction.pk}


@pytest.mark.django_db
def test_export_configuration_merges_fsp_and_config_lists_and_overrides_scalars():
    from factories import FinancialServiceProviderConfigFactory

    fsp = FinancialServiceProviderFactory.create(
        configuration={"email": {"to": ["base@example.com"], "subject": "Base subject", "body": "Base body"}}
    )
    delivery_mechanism = DeliveryMechanismFactory.create()
    office = OfficeFactory.create()
    country = CountryFactory.create()
    FinancialServiceProviderConfigFactory.create(
        fsp=fsp,
        delivery_mechanism=delivery_mechanism,
        office=office,
        country=country,
        configuration={"email": {"to": ["override@example.com"], "subject": "Override subject"}},
    )
    ExportTemplateFactory.create(
        fsp=fsp, delivery_mechanism=delivery_mechanism, office=office, country=country, query="r#{{ obj.record_code }}"
    )
    instruction = PaymentInstructionFactory.create(
        fsp=fsp,
        delivery_mechanism=delivery_mechanism,
        office=office,
        country=country,
        payload={},
        status=PaymentInstructionState.READY,
    )
    PaymentRecordFactory.create(parent=instruction, record_code="REC-001")

    config = EmailExportProcessor(fsp).export_configuration(instruction)

    assert config["email"]["to"] == ["base@example.com", "override@example.com"]
    assert config["email"]["subject"] == "Override subject"
    assert config["email"]["body"] == "Base body"


@pytest.mark.django_db
def test_email_export_processor_dedupes_recipient_lists():
    fsp = FinancialServiceProviderFactory.create(
        configuration={"email": {"to": ["a@example.com", "A@example.com", "", "b@example.com"]}}
    )
    template = ExportTemplateFactory.create(fsp=fsp, query="r#{{ obj.record_code }}")
    instruction = PaymentInstructionFactory.create(fsp=fsp, payload={"to": ["b@example.com", "c@example.com"]})
    PaymentRecordFactory.create(parent=instruction, record_code="REC-001")

    with patch("hope_payment_gateway.apps.gateway.processors.EmailMessage") as message_cls:
        EmailExportProcessor(fsp).export(instruction, template=template)

    assert message_cls.call_args.kwargs["to"] == ["b@example.com", "c@example.com", "a@example.com"]


@pytest.mark.django_db
def test_export_requires_template():
    fsp = FinancialServiceProviderFactory.create()
    instruction = PaymentInstructionFactory.create(fsp=fsp)
    with pytest.raises(ValueError, match="No template found"):
        EmailExportProcessor(fsp).export(instruction)


@pytest.mark.django_db
def test_export_configuration_without_country_uses_base_config():
    fsp = FinancialServiceProviderFactory.create(configuration={"email": {"to": ["base@example.com"]}})
    instruction = PaymentInstructionFactory.create(fsp=fsp, country=None, delivery_mechanism=None)
    assert EmailExportProcessor(fsp).export_configuration(instruction) == {"email": {"to": ["base@example.com"]}}


@pytest.mark.django_db
def test_ftp_export_processor_requires_username_and_password_env():
    instruction, template = _instruction_with_template(
        fsp_configuration={"ftp": {"host": "ftp.example.com"}},
    )
    with pytest.raises(ValueError, match="No FTP username configured"):
        FTPExportProcessor(instruction.fsp).export(instruction)

    instruction2, _ = _instruction_with_template(
        fsp_configuration={"ftp": {"host": "ftp.example.com", "username": "u", "password_env": "MISSING"}},
        record_code="REC-002",
    )
    with pytest.raises(ValueError, match="MISSING"):
        FTPExportProcessor(instruction2.fsp).export(instruction2)


@pytest.mark.django_db
def test_get_export_processor_accepts_template_compat():
    instruction, template = _instruction_with_template(fsp_strategy=EmailExportProcessor)
    processor = get_export_processor(template)
    assert isinstance(processor, EmailExportProcessor)


@pytest.mark.django_db
def test_process_export_without_template():
    instruction = PaymentInstructionFactory.create(payload={})
    with pytest.raises(ValueError, match="No template found"):
        process_export(instruction, to="user@example.com")


@pytest.mark.django_db
def test_export_processor_base_deliver_not_implemented():
    from hope_payment_gateway.apps.gateway.processors import ExportProcessor

    instruction, template = _instruction_with_template()
    processor = ExportProcessor(instruction.fsp)
    export_file = processor.build(instruction, template)

    with pytest.raises(NotImplementedError):
        processor.deliver(export_file, config={}, instruction=instruction)
