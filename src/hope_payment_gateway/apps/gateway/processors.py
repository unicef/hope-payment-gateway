from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.mail import EmailMessage

from hope_payment_gateway.apps.gateway.export import ExportFile, render_export_file
from hope_payment_gateway.apps.gateway.registry import FSPProcessor
from hope_payment_gateway.libs.ftp_export import FTPExportClient, FTPExportConfiguration

if TYPE_CHECKING:  # pragma: no cover
    from hope_payment_gateway.apps.gateway.models import ExportTemplate, PaymentInstruction

logger = logging.getLogger(__name__)


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[str]:
    """Normalise a recipient setting to a list of addresses."""
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return [str(item) for item in value if item]


class ExportProcessor(FSPProcessor):
    """Base class for export delivery strategies.

    The strategy field on ``ExportTemplate`` instantiates the processor with
    the template that selected it, so a processor knows both the template and
    its Financial Service Provider.
    """

    def __init__(self, template: ExportTemplate) -> None:
        self.template = template
        super().__init__(template.fsp)

    @property
    def configuration(self) -> dict[str, Any]:
        """Return the effective FSP configuration for this template.

        Country/delivery-mechanism specific configuration takes precedence over
        the FSP base configuration, mirroring how FSP clients are configured.
        """
        if self.template.country and self.template.delivery_mechanism:
            return self.get_configuration(self.template.country, self.template.delivery_mechanism.code)
        return dict(self.fsp.configuration or {})

    def build(self, instruction: PaymentInstruction) -> ExportFile:
        """Render the export file for the given payment instruction."""
        return render_export_file(instruction, self.template)

    def deliver(self, export_file: ExportFile, **options: Any) -> None:
        """Deliver an already rendered export file."""
        raise NotImplementedError

    def process(self, instruction: PaymentInstruction, **options: Any) -> ExportFile:
        """Render the export and hand it to the processor delivery mechanism."""
        export_file = self.build(instruction)
        self.deliver(export_file, **options)
        return export_file


class EmailExportProcessor(ExportProcessor):
    """Send the generated export file as an email attachment.

    Recipients and the message can be configured on the FSP configuration::

        {
            "email": {
                "to": ["fsp@example.com"],
                "cc": [],
                "subject": "Payment instruction export",
                "body": "Please find the export attached.",
                "from_email": "gateway@example.com"
            }
        }

    A ``to`` passed to :meth:`process` (for example the requesting user's email)
    takes precedence over the configured recipients.
    """

    def deliver(self, export_file: ExportFile, **options: Any) -> None:
        configuration = _mapping(self.configuration.get("email"))

        recipients = _as_list(options.get("to") or configuration.get("to") or configuration.get("recipients"))
        if not recipients:
            raise ValueError("No email recipient configured")

        subject = (
            options.get("subject")
            or configuration.get("subject")
            or f"Payment instruction export: {export_file.filename}"
        )
        body = (
            options.get("body")
            or configuration.get("body")
            or "Please find the requested payment instruction export attached."
        )
        from_email = (
            options.get("from_email")
            or configuration.get("from_email")
            or configuration.get("from")
            or settings.DEFAULT_FROM_EMAIL
        )
        cc = _as_list(options.get("cc") or configuration.get("cc"))
        bcc = _as_list(options.get("bcc") or configuration.get("bcc"))

        message = EmailMessage(
            subject=subject,
            body=body,
            from_email=from_email,
            to=recipients,
            cc=cc,
            bcc=bcc,
        )
        message.attach(export_file.filename, export_file.content, export_file.content_type)
        message.send()
        logger.info("Emailed export %s to %s", export_file.filename, recipients)


class FTPExportProcessor(ExportProcessor):
    """Upload the generated export file to an FTP/SFTP server.

    Connection settings are read from the ``ftp`` key of the FSP
    configuration::

        {
            "ftp": {
                "host": "ftp.example.com",
                "port": 22,
                "protocol": "sftp",
                "username": "user",
                "password_env": "FTP_EXAMPLE_PASSWORD",
                "path": "/uploads"
            }
        }

    ``password_env`` names the Django setting (normally an environment
    variable) holding the password, so the secret never appears in the
    database or the admin. A literal ``password`` is still accepted for
    backward compatibility.

    ``protocol`` may be ``sftp`` (default) or ``ftp``. All connection
    settings are read from the retrieved export configuration; the separate
    Western Union FTP settings are not used.
    """

    def deliver(self, export_file: ExportFile, **options: Any) -> None:
        configuration = _mapping(self.configuration.get("ftp"))
        ftp_configuration = FTPExportConfiguration.from_mapping(configuration)
        if not ftp_configuration.host:
            raise ValueError("No FTP host configured")
        if not ftp_configuration.username:
            raise ValueError("No FTP username configured")
        password_env = configuration.get("password_env")
        if password_env and not ftp_configuration.password:
            raise ValueError(f"No FTP password found in setting {password_env}")

        remote_folder = options.get("remote_folder") or configuration.get("path") or "."
        filename = options.get("filename") or export_file.filename

        client = FTPExportClient(ftp_configuration)
        try:
            remote_path = client.upload(filename, export_file.content, remote_folder=remote_folder)
        finally:
            client.disconnect()
        logger.info("Uploaded export %s to %s", export_file.filename, remote_path)


def get_export_processor(template: ExportTemplate) -> ExportProcessor:
    """Return the processor configured on the template, defaulting to email."""
    processor = template.strategy
    if isinstance(processor, ExportProcessor):
        return processor
    return EmailExportProcessor(template)
