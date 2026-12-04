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
from hope_payment_gateway.apps.gateway.processors import (
    EmailExportProcessor,
    FTPExportProcessor,
    get_export_processor,
)
from hope_payment_gateway.apps.gateway.registry import DefaultProcessor
from hope_payment_gateway.libs.ftp_export import FTPExportConfiguration


def _instruction_with_template(**template_kwargs):
    fsp = FinancialServiceProviderFactory.create(configuration=template_kwargs.pop("fsp_configuration", None))
    delivery_mechanism = DeliveryMechanismFactory.create()
    office = OfficeFactory.create()
    country = CountryFactory.create()
    template = ExportTemplateFactory.create(
        fsp=fsp,
        delivery_mechanism=delivery_mechanism,
        office=office,
        country=country,
        query="Record#{{ obj.record_code }}",
        **template_kwargs,
    )
    instruction = PaymentInstructionFactory.create(
        fsp=fsp,
        delivery_mechanism=delivery_mechanism,
        office=office,
        country=country,
    )
    PaymentRecordFactory.create(parent=instruction, record_code="REC-001", remote_id="PR-001")
    return instruction, template


@pytest.mark.django_db
def test_email_export_processor_sends_attachment():
    instruction, template = _instruction_with_template(strategy=fqn(EmailExportProcessor))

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
def test_email_export_processor_uses_configured_recipients():
    instruction, template = _instruction_with_template(
        strategy=fqn(EmailExportProcessor),
        fsp_configuration={
            "email": {
                "to": "fsp@example.com, ops@example.com",
                "cc": ["cc@example.com"],
                "subject": "Configured subject",
                "body": "Configured body",
            }
        },
    )

    with patch("hope_payment_gateway.apps.gateway.processors.EmailMessage") as message_cls:
        EmailExportProcessor(template).process(instruction)

    kwargs = message_cls.call_args.kwargs
    assert kwargs["to"] == ["fsp@example.com", "ops@example.com"]
    assert kwargs["cc"] == ["cc@example.com"]
    assert kwargs["subject"] == "Configured subject"
    assert kwargs["body"] == "Configured body"


@pytest.mark.django_db
def test_email_export_processor_requires_recipient(settings):
    settings.DEFAULT_FROM_EMAIL = "test@example.com"
    instruction, template = _instruction_with_template(strategy=fqn(EmailExportProcessor))

    with pytest.raises(ValueError, match="No email recipient configured"):
        EmailExportProcessor(template).process(instruction)


@pytest.mark.django_db
def test_ftp_export_processor_uploads_file():
    instruction, template = _instruction_with_template(
        strategy=fqn(FTPExportProcessor),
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
        export_file = FTPExportProcessor(template).process(instruction)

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
def test_ftp_export_processor_allows_option_overrides():
    instruction, template = _instruction_with_template(
        strategy=fqn(FTPExportProcessor),
        fsp_configuration={"ftp": {"host": "ftp.example.com", "username": "ftp-user", "password": "ftp-pass"}},
    )

    with patch("hope_payment_gateway.apps.gateway.processors.FTPExportClient") as client_cls:
        FTPExportProcessor(template).process(
            instruction,
            filename="custom.csv",
            remote_folder="/custom",
        )

    client_cls.return_value.upload.assert_called_once_with(
        "custom.csv", client_cls.return_value.upload.call_args.args[1], remote_folder="/custom"
    )


@pytest.mark.django_db
def test_ftp_export_processor_requires_host():
    instruction, template = _instruction_with_template(strategy=fqn(FTPExportProcessor))

    with pytest.raises(ValueError, match="No FTP host configured"):
        FTPExportProcessor(template).process(instruction)


@pytest.mark.django_db
def test_ftp_export_processor_requires_username():
    instruction, template = _instruction_with_template(
        strategy=fqn(FTPExportProcessor),
        fsp_configuration={"ftp": {"host": "ftp.example.com"}},
    )

    with pytest.raises(ValueError, match="No FTP username configured"):
        FTPExportProcessor(template).process(instruction)


@pytest.mark.django_db
def test_ftp_export_processor_requires_password_env_value():
    instruction, template = _instruction_with_template(
        strategy=fqn(FTPExportProcessor),
        fsp_configuration={
            "ftp": {
                "host": "ftp.example.com",
                "username": "user",
                "password_env": "MISSING_FTP_PASSWORD",
            }
        },
    )

    with pytest.raises(ValueError, match="MISSING_FTP_PASSWORD"):
        FTPExportProcessor(template).process(instruction)


@pytest.mark.django_db
def test_export_processor_configuration_without_country():
    fsp = FinancialServiceProviderFactory.create(configuration={"email": {"to": "fsp@example.com"}})
    template = ExportTemplateFactory.create(fsp=fsp, country=None, query="Record#{{ obj.record_code }}")

    processor = EmailExportProcessor(template)

    assert processor.configuration == {"email": {"to": "fsp@example.com"}}


@pytest.mark.django_db
def test_get_export_processor_defaults_to_email():
    instruction, template = _instruction_with_template(strategy=fqn(DefaultProcessor))

    processor = get_export_processor(template)

    assert isinstance(processor, EmailExportProcessor)
    assert processor.template == template


@pytest.mark.django_db
def test_get_export_processor_returns_configured_processor():
    instruction, template = _instruction_with_template(strategy=fqn(FTPExportProcessor))

    processor = get_export_processor(template)

    assert isinstance(processor, FTPExportProcessor)
