from unittest.mock import patch

import pytest
from factories import FinancialServiceProviderFactory, PaymentInstructionFactory
from strategy_field.utils import fqn

from hope_payment_gateway.apps.fsp.moneygram.handlers import MoneyGramHandler
from hope_payment_gateway.apps.fsp.palpay.handlers import PalPayHandler
from hope_payment_gateway.apps.fsp.western_union.handlers import WesternUnionHandler
from hope_payment_gateway.apps.gateway.models import AsyncJob


@pytest.mark.parametrize(
    ("handler_cls", "client_path", "group_key"),
    [
        (
            WesternUnionHandler,
            "hope_payment_gateway.api.western_union.client.WesternUnionClient",
            "wu-send-instruction",
        ),
        (MoneyGramHandler, "hope_payment_gateway.api.moneygram.client.MoneyGramClient", "mg-send-instruction"),
        (PalPayHandler, "hope_payment_gateway.api.palpay.client.PalPayClient", "pal-send-instruction"),
    ],
)
@pytest.mark.django_db
def test_api_handlers_execute_and_process(handler_cls, client_path, group_key):
    fsp = FinancialServiceProviderFactory.create(strategy=fqn(handler_cls))
    instruction = PaymentInstructionFactory.create(fsp=fsp)

    with patch("hope_payment_gateway.apps.fsp.tasks_utils.notify_records_to_fsp") as notify:
        fsp.strategy.execute(instruction)

    notify.assert_called_once()
    assert notify.call_args.args[1] == instruction.id

    job = fsp.strategy.process(instruction)
    assert isinstance(job, AsyncJob)
    assert job.instruction == instruction
    assert job.group_key == group_key
    assert job.config == {"payment_instruction_id": instruction.pk}
