# Status check and status update

Who is this for? Payment operators and integrators who need to verify a Western Union (WU) transfer or reconcile a Payment Record with WU.

> **TL;DR**
>
> - **Check Status** calls WU `PayStatus` and displays the response. It never writes to the Payment Record.
> - **Status Update** calls the same service, reads `pay_status_description`, and writes the matching status and payout details.
> - Missing, unreadable, or unknown `pay_status_description` values leave the record unchanged.

## What each action does

Both actions call the WU `PayStatus` SOAP service through `WesternUnionClient.status(transaction_id, update)`. The `update` flag is the only difference:

| Action | Where you run it | `update` | Effect |
| --- | --- | --- | --- |
| Status check | **Check Status** button on a Payment Record | `False` | Calls WU and returns the response for inspection. No database write. |
| Status update | **Status Update** button on a Payment Record | `True` | Calls WU and updates the record when the WU status maps to a different internal status. |
| Bulk status update | **Western Union: update status** admin action | `True` | Queues an `AsyncJob` that runs the same update for each selected record that has an MTCN. |

The shared `FSPClient.status_update` helper delegates to the same call with `update=True`. Integrators who call the client directly can use it instead of passing the flag manually.

The two admin buttons require the `western_union.can_check_status` and `western_union.can_update_status` permissions respectively. The bulk action also requires `western_union.can_update_status`.

If the Payment Record has no `auth_code`, the admin buttons show **Missing MTCN** and make no WU call. The bulk action skips records with an empty `auth_code`.

## How the request is built

1. The client loads the Payment Record by `fsp_code` and the configured WU vendor number.
2. It uses the record's `auth_code` as the Money Transfer Control Number (MTCN). If `auth_code` is empty, it falls back to `fsp_data["mtcn"]`.
3. It sends `fsp_data["foreign_remote_system"]` and the H2H channel (`CHANNEL`, version `9500`) to `PayStatus_Service_H2H`. The SOAP port is selected by `WESTERN_UNION_WHITELISTED_ENV`.
4. The response is returned with `title`, `code`, `content_request`, `content_response`, and error fields. A successful call has `code: 200`.

## How `pay_status_description` is interpreted

`pay_status_description` is the WU field that tells the gateway what happened to the transfer. The client reads it from the first entry in `content_response.payment_transactions.payment_transaction`:

```json
{
  "content_response": {
    "payment_transactions": {
      "payment_transaction": [
        {
          "pay_status_description": "PAID",
          "financials": {"originators_principal_amount": 100000},
          "paid_date": "12/18/24"
        }
      ]
    }
  }
}
```

The client uses this field **only when `update=True`**. A status check leaves the record untouched even when WU reports a different status.

| `pay_status_description` | Internal state | What the client writes |
| --- | --- | --- |
| `PAID` | `TRANSFERRED_TO_BENEFICIARY` | Status, `message="Transferred to Beneficiary*"`, `success=True`, `payout_amount`, and `payout_date`. |
| `WCQ` | `TRANSFERRED_TO_FSP` | Status, `message="Transferred to FSP*"`, and `success=True`. |
| `CAN` | `CANCELLED` | Status, `message="Cancelled*"`, and `success=True`. |
| `REF` | `REFUND` | Status, `message="Refunded*"`, and `success=True`. |
| Any other value | None | The record is unchanged. |

The lookup is an exact, case-sensitive string match. For example, a descriptive value such as `W/C` is ignored rather than treated as `WCQ`.

The trailing `*` in the four messages above identifies values written by this WU status update.

### Payout details for `PAID`

- `payout_amount` is taken from `financials.originators_principal_amount` and divided by 100 to convert WU minor units to major currency units.
- `payout_date` is parsed from `paid_date` in `MM/DD/YY` format. If `paid_date` is missing or cannot be parsed, the client tries `filing_date` in the same format.
- If either value is absent or cannot be read, that field keeps its existing value.

## Update rules and failures

- The client writes only when the mapped state differs from the record's current `status`.
- The update happens inside a single database transaction. It sets model fields directly, so it does not validate the transition through `PaymentRecordFlow`.
- If the upstream call reports a `code` other than `200` or `None`, the client returns the response as-is and does not update the record.
- If `pay_status_description` cannot be read, the client returns `code: 400`, a title such as `Missing key in WU status response: 'pay_status_description'`, and the original response in `error`. The record is unchanged.
- An unrecognized `pay_status_description` is ignored without an error.

## Run a status check or update

1. Open the Payment Record in Django admin.
2. Choose **Check Status** to inspect WU's answer, or **Status Update** to reconcile the record.
3. To reconcile many records, select them in the Payment Record list and run **Western Union: update status**. Confirm the scheduled record count in the admin message.
4. Reopen the record to verify `status`, `message`, `success`, and, for `PAID`, `payout_amount` and `payout_date`.

If **Status Update** receives a failed WU response (for example a non-`200` code or a missing `pay_status_description`), the admin shows a warning and the record remains unchanged.

## Next steps

- See [Statuses](statuses.md) for the business meaning of WU notification codes.
- See [Workflow](workflow.md) for how transactions are sent to WU and how notifications are received.
