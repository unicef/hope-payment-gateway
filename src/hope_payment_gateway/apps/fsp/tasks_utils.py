import logging

from django.utils.module_loading import import_string
from strategy_field.utils import fqn
from viewflow.fsm import NoTransition, TransitionNotAllowed

from hope_payment_gateway.apps.core.tasks import lock_job
from hope_payment_gateway.apps.fsp.exceptions import (
    InvalidCorridorError,
    PayloadError,
    TokenError,
)
from hope_payment_gateway.apps.gateway.models import (
    AsyncJob,
    PaymentInstruction,
    PaymentInstructionState,
    PaymentRecord,
    PaymentRecordState,
)


def notify_records_to_fsp(client_fqn, instruction_id):
    client = import_string(client_fqn)()
    pi = PaymentInstruction.objects.get(id=instruction_id)
    total = 0
    success_count = 0
    for record in PaymentRecord.objects.filter(parent=pi, status=PaymentRecordState.PENDING):
        total += 1
        try:
            client.create_transaction(record.get_payload())
            success_count += 1
        except (
            TokenError,
            PayloadError,
            InvalidCorridorError,
        ):
            logging.warning(f"{record.record_code} transaction did not succeed")
        except (
            NoTransition,
            TransitionNotAllowed,
        ):
            record.refresh_from_db()
            if record.status == PaymentRecordState.TRANSFERRED_TO_FSP:
                success_count += 1
            else:
                logging.warning(f"{record.record_code} transaction did not succeed")
    if total > 0 and success_count == total:
        pi.status = PaymentInstructionState.PROCESSED
        pi.save()


def queue_notify_instruction(instruction: PaymentInstruction, fsp_name: str, action, group_key: str) -> AsyncJob:
    """Queue a per-instruction notify job for an FSP."""
    job = AsyncJob.objects.create(
        description=f"Send Instruction to {fsp_name}",
        type=AsyncJob.JobType.STANDARD_TASK,
        action=fqn(action),
        config={"instruction_id": instruction.id},
        instruction=instruction,
        group_key=group_key,
    )
    with lock_job(job):
        job.queue()
    return job


def send_to_fsp(fsp, fsp_vendor_number, action_fqn, group_key):
    logging.info(f"{fsp} Task started")

    qs = PaymentInstruction.objects.select_related("fsp").filter(
        status=PaymentInstructionState.READY,
        fsp__vendor_number=fsp_vendor_number,
        active=True,
    )
    for records_count, pi in enumerate(qs, start=1):
        logging.info(f"Processing payment instruction {pi.external_code}")
        logging.info(f"Sending {records_count} records {pi} to {fsp}")
        queue_notify_instruction(pi, fsp, action_fqn, group_key)

    logging.info(f"{fsp} Task completed")
