from hope_payment_gateway.apps.gateway.registry import FSPProcessor


class MoneyGramHandler(FSPProcessor):
    """Strategy handler for MoneyGram FSP integration.

    Registered in the FSP processor registry. Configuration and
    transaction logic live in the MoneyGram API client.
    """

    def execute(self, instruction):
        from strategy_field.utils import fqn  # noqa: PLC0415

        from hope_payment_gateway.api.moneygram.client import MoneyGramClient  # noqa: PLC0415
        from hope_payment_gateway.apps.fsp.tasks_utils import notify_records_to_fsp  # noqa: PLC0415

        notify_records_to_fsp(fqn(MoneyGramClient), instruction.id)

    def process(self, instruction):
        from strategy_field.utils import fqn  # noqa: PLC0415

        from hope_payment_gateway.apps.gateway.actions import process_payment_instruction  # noqa: PLC0415
        from hope_payment_gateway.apps.gateway.models import AsyncJob  # noqa: PLC0415

        job = AsyncJob.objects.create(
            description="Send Instruction to MoneyGram",
            type=AsyncJob.JobType.STANDARD_TASK,
            action=fqn(process_payment_instruction),
            config={"payment_instruction_id": instruction.pk},
            instruction=instruction,
            group_key="mg-send-instruction",
        )
        job.queue()
        return job
