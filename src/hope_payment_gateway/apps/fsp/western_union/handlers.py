from hope_payment_gateway.apps.gateway.registry import FSPProcessor


class WesternUnionHandler(FSPProcessor):
    """Strategy handler for Western Union FSP integration.

    Registered in the FSP processor registry. Configuration and
    transaction logic live in the Western Union API client.
    """

    def execute(self, instruction):
        from strategy_field.utils import fqn  # noqa: PLC0415

        from hope_payment_gateway.api.western_union.client import WesternUnionClient  # noqa: PLC0415
        from hope_payment_gateway.apps.fsp.tasks_utils import notify_records_to_fsp  # noqa: PLC0415

        notify_records_to_fsp(fqn(WesternUnionClient), instruction.id)

    def process(self, instruction):
        from strategy_field.utils import fqn  # noqa: PLC0415

        from hope_payment_gateway.apps.gateway.actions import process_payment_instruction  # noqa: PLC0415
        from hope_payment_gateway.apps.gateway.models import AsyncJob  # noqa: PLC0415

        job = AsyncJob.objects.create(
            description="Send Instruction to WesternUnion",
            type=AsyncJob.JobType.STANDARD_TASK,
            action=fqn(process_payment_instruction),
            config={"payment_instruction_id": instruction.pk},
            instruction=instruction,
            group_key="wu-send-instruction",
        )
        job.queue()
        return job
