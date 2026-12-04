import logging
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.mail import EmailMessage

from hope_payment_gateway.apps.gateway.export import ExportFile, render_export_file
from hope_payment_gateway.apps.gateway.registry import FSPProcessor
from hope_payment_gateway.libs.ftp_export import FTPExportClient, FTPExportConfiguration

if TYPE_CHECKING:  # pragma: no cover
    from hope_payment_gateway.apps.gateway.models import AsyncJob, ExportTemplate, PaymentInstruction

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


def _dedupe(values: list[str]) -> list[str]:
    """Return values without duplicates, preserving order."""
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = value.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(value.strip())
    return result


class ExportProcessor(FSPProcessor):
    """Base class for file-based FSP payment channels.

    File-based processors render a payment instruction using an
    ``ExportTemplate`` and deliver the resulting file (email, FTP, ...).
    They are registered in the FSP ``registry`` so they can be selected as
    ``FinancialServiceProvider.strategy``.
    """

    def export_configuration(self, instruction: PaymentInstruction) -> dict[str, Any]:
        """Return the effective FSP configuration for the given instruction."""
        if instruction.country and instruction.delivery_mechanism:
            return self.get_configuration(instruction.country, instruction.delivery_mechanism.code)
        return dict(self.fsp.configuration or {})

    def build(self, instruction: PaymentInstruction, template: ExportTemplate) -> ExportFile:
        """Render the export file for the given payment instruction."""
        return render_export_file(instruction, template)

    def deliver(
        self,
        export_file: ExportFile,
        config: dict[str, Any],
        instruction: PaymentInstruction,
        **options: Any,
    ) -> None:
        """Deliver an already rendered export file."""
        raise NotImplementedError

    def export(
        self,
        instruction: PaymentInstruction,
        template: ExportTemplate | None = None,
        **options: Any,
    ) -> ExportFile:
        """Render the export and hand it to the delivery mechanism."""
        template = template or instruction.selected_export
        if not template:
            raise ValueError("No template found")
        export_file = self.build(instruction, template)
        config = self.export_configuration(instruction)
        self.deliver(export_file, config=config, instruction=instruction, **options)
        return export_file

    def execute(
        self,
        instruction: PaymentInstruction,
        template: ExportTemplate | None = None,
        **options: Any,
    ) -> ExportFile:
        """Export and mark the instruction as processed."""
        export_file = self.export(instruction, template=template, **options)
        from hope_payment_gateway.apps.gateway.flows import PaymentInstructionFlow  # noqa: PLC0415

        flow = PaymentInstructionFlow(instruction)
        flow.process()
        instruction.save()
        return export_file

    def process(
        self,
        instruction: PaymentInstruction,
        template: ExportTemplate | None = None,
        **options: Any,
    ) -> "AsyncJob":
        """Queue an async job that exports and processes the instruction."""
        from strategy_field.utils import fqn  # noqa: PLC0415

        from hope_payment_gateway.apps.gateway.actions import process_payment_instruction  # noqa: PLC0415
        from hope_payment_gateway.apps.gateway.models import AsyncJob  # noqa: PLC0415

        job = AsyncJob.objects.create(
            description="Process payment instruction export",
            type=AsyncJob.JobType.STANDARD_TASK,
            action=fqn(process_payment_instruction),
            config={"payment_instruction_id": instruction.pk},
            instruction=instruction,
            group_key="export-send-instruction",
        )
        job.queue()
        return job


class EmailExportProcessor(ExportProcessor):
    """Send the generated export file as an email attachment.

    Recipients and the message can be configured on the FSP configuration or
    on the payment instruction payload. Recipient lists (``to``/``cc``/``bcc``)
    are merged from payload and FSP configuration. Explicit ``to``/``cc``/``bcc``
    passed to :meth:`export` takes precedence over both.

    FSP configuration::

        {
            "email": {
                "to": ["fsp@example.com"],
                "cc": [],
                "subject": "Payment instruction export",
                "body": "Please find the export attached.",
                "from_email": "gateway@example.com"
            }
        }

    Payment instruction payload (supported keys)::

        {
            "to": ["fsp@example.com"],
            "cc": [],
            "bcc": [],
            "email_subject": "...",
            "email_body": "...",
            "email_from": "gateway@example.com"
        }

    ``payload["email"]`` is also supported as a string/list of recipients or a
    dict with ``to``/``cc``/``bcc``/``subject``/``body``/``from_email``.
    """

    def deliver(
        self,
        export_file: ExportFile,
        config: dict[str, Any],
        instruction: PaymentInstruction,
        **options: Any,
    ) -> None:
        configuration = _mapping(config.get("email"))
        payload = _mapping(getattr(instruction, "payload", None))
        payload_email = payload.get("email")
        payload_email_cfg = _mapping(payload_email)

        payload_email_value = payload_email if isinstance(payload_email, (str, list, tuple)) else None
        option_recipients = _as_list(options.get("to"))
        payload_recipients = _as_list(
            payload.get("to")
            or payload.get("recipients")
            or payload.get("emails")
            or payload_email_value
            or payload_email_cfg.get("to")
            or payload_email_cfg.get("recipients")
        )
        config_recipients = _as_list(configuration.get("to") or configuration.get("recipients"))

        # Explicit "to" option wins (e.g. download/email_me to requesting user).
        # Otherwise merge instruction payload and FSP configuration recipients.
        recipients = option_recipients or _dedupe(payload_recipients + config_recipients)
        if not recipients:
            raise ValueError("No email recipient configured")

        subject = (
            options.get("subject")
            or payload.get("email_subject")
            or payload_email_cfg.get("subject")
            or configuration.get("subject")
            or f"Payment instruction export: {export_file.filename}"
        )
        body = (
            options.get("body")
            or payload.get("email_body")
            or payload_email_cfg.get("body")
            or configuration.get("body")
            or "Please find the requested payment instruction export attached."
        )
        from_email = (
            options.get("from_email")
            or payload.get("email_from")
            or payload_email_cfg.get("from_email")
            or payload_email_cfg.get("from")
            or configuration.get("from_email")
            or configuration.get("from")
            or settings.DEFAULT_FROM_EMAIL
        )
        option_cc = _as_list(options.get("cc"))
        cc = option_cc or _dedupe(
            _as_list(payload.get("cc") or payload_email_cfg.get("cc")) + _as_list(configuration.get("cc"))
        )

        option_bcc = _as_list(options.get("bcc"))
        bcc = option_bcc or _dedupe(
            _as_list(payload.get("bcc") or payload_email_cfg.get("bcc")) + _as_list(configuration.get("bcc"))
        )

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

    def deliver(
        self,
        export_file: ExportFile,
        config: dict[str, Any],
        instruction: PaymentInstruction,
        **options: Any,
    ) -> None:
        configuration = _mapping(config.get("ftp"))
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


def get_export_processor(
    instruction_or_template: PaymentInstruction | ExportTemplate,
    template: ExportTemplate | None = None,
) -> ExportProcessor:
    """Return the file-export processor for the given instruction.

    For backward compatibility, a template may be passed as the first argument;
    in that case the processor is resolved from ``template.fsp.strategy``.
    When the FSP strategy is not a file-export processor, defaults to
    :class:`EmailExportProcessor`.
    """
    from hope_payment_gateway.apps.gateway.models import PaymentInstruction  # noqa: PLC0415

    if isinstance(instruction_or_template, PaymentInstruction):
        instruction = instruction_or_template
        fsp = instruction.fsp
    else:
        template = instruction_or_template
        fsp = template.fsp

    processor = fsp.strategy
    if isinstance(processor, ExportProcessor):
        return processor
    return EmailExportProcessor(fsp)
