# Export

Each Payment Instruction is exported according to an `ExportTemplate`. The template
describes how to turn the instruction's Payment Records into a CSV file.

## Overview

The same export engine backs:

- the **`export_as_template`** admin action (and the per-instruction **Export** button)
- file-based FSP processing (`EmailExportProcessor` / `FTPExportProcessor`)
- the **`GET /api/rest/payment_instructions/{remote_id}/download/`** and
  **`POST /api/rest/payment_instructions/{remote_id}/email_me/`** REST endpoints

## ExportTemplate

An `ExportTemplate` defines the **file format** for a payment instruction export
(columns, header, CSV options). Delivery is handled by the FSP strategy.

| Field | Description |
| --- | --- |
| `fsp` | Financial Service Provider the template applies to (required) |
| `delivery_mechanism` | Delivery mechanism the template applies to (required) |
| `office` | Office the template applies to (optional; `NULL` = not office-bound) |
| `country` | Country the template applies to (optional) |
| `config_key` | Arbitrary identifier for the template (unique per FSP) |
| `query` | One line per column, see [Query format](#query-format) |
| `header` | Whether a header row is written (`True` by default) |
| `delimiter` | CSV delimiter (`,` by default) |
| `quotechar` | CSV quote character (`'` by default) |
| `quoting` | CSV quoting strategy: All, Minimal, None or Non Numeric (`All` by default) |
| `escapechar` | CSV escape character (empty by default) |

### Template selection

`PaymentInstruction.selected_export` resolves the template for an instruction:

1. If the instruction has a forced `export` FK set, that template is used.
2. Otherwise the **first** `ExportTemplate` matching the instruction's `fsp`,
   `delivery_mechanism`, `office` and `country` is used, preferring templates
   that are not office-bound (office `NULL` last, i.e. `ORDER BY office ASC NULLS LAST`).

If no template matches, export fails with `"No template found"`.

### Query format

Each line of `query` is a Django template rendered against a single Payment Record as
`{{ obj }}`. The line is split on the first `#`: the part before `#` becomes the
column header, the part after `#` becomes the Django template.

Example:

```text
Record Code#{{ obj.record_code }}
Message#{{ obj.message }}
Amount#{{ obj.payout_amount }}
FSP#{{ obj.parent.fsp.name }}
Status#{{ obj.status }}
```

Render values are coerced to strings. `date`, `time` and `datetime` values are
formatted using the configured date/time formats (`DATETIME_FORMAT`, `DATE_FORMAT`,
`TIME_FORMAT`).

When the template is driven by expressions without explicit headers, header labels are
derived from the expressions and cleaned (`{{ obj.record_code }}` becomes `record code`).

Tips:

- Use `{{ obj.parent.xxx }}` to reach fields on the parent Payment Instruction
  (e.g. `{{ obj.parent.fsp.name }}`, `{{ obj.parent.external_code }}`).
- Keep one column per line; blank lines produce empty columns.
- Test the template from the admin **Export** button before relying on automated flows.

## File-based FSP processors

File-based payment channels are FSP strategies (same `registry` as API handlers like
Western Union / MoneyGram / PalPay). Select the handler on
`FinancialServiceProvider.strategy`:

| Processor | Delivery |
| --- | --- |
| `EmailExportProcessor` | Renders the CSV and emails it as an attachment |
| `FTPExportProcessor` | Renders the CSV and uploads it over SFTP (default) or FTP |

These processors use `PaymentInstruction.selected_export` to render the file, then
deliver it using the resolved FSP configuration.

The REST `download` and `email_me` endpoints are email-only and always email the
requesting user (they do not use the FSP strategy).

## Configuration

Processor settings are read from FSP configuration JSON.

### Configuration resolution

Configuration is resolved from `FinancialServiceProvider.configuration` and enriched
with the matching `FinancialServiceProviderConfig.configuration` (by country and
delivery mechanism):

- nested dicts are merged recursively;
- lists are extended (scalar values are deduped, order preserved);
- scalar values are overridden by the more specific config.

Example:

```json
// FinancialServiceProvider.configuration
{ "email": { "to": ["base@example.com"], "subject": "Base subject", "body": "Base body" } }

// FinancialServiceProviderConfig.configuration
{ "email": { "to": ["override@example.com"], "subject": "Override subject" } }

// Resolved config
{ "email": { "to": ["base@example.com", "override@example.com"], "subject": "Override subject", "body": "Base body" } }
```

### Email configuration

**FSP/FSPConfig configuration**

```json
{
  "email": {
    "to": ["domenico@example.com", "macioce@example.com"],
    "cc": [],
    "bcc": [],
    "subject": "Payment instruction export",
    "body": "Please find the export attached.",
    "from_email": "gateway@example.com"
  }
}
```

`to` can be a list or a comma-separated string.

**Payment Instruction payload (per-instruction)**

Recipients can also come from `PaymentInstruction.payload`. Recipient lists
(`to`/`cc`/`bcc`) are merged from payload and FSP configuration. If an explicit `to`
is passed by the caller (for example `download`/`email_me` passes the requesting
user), that explicit `to` wins.

```json
{
  "to": ["stefano@example.com", "nikola@example.com"],
  "cc": [],
  "bcc": [],
  "email_subject": "Payment instruction export",
  "email_body": "Please find the export attached.",
  "email_from": "gateway@example.com"
}
```

`payload["email"]` is also supported as a string/list or as a dict with
`to`/`cc`/`bcc`/`subject`/`body`/`from_email`.

### FTP configuration

```json
{
  "ftp": {
    "host": "ftp.example.com",
    "port": 22,
    "protocol": "sftp",
    "username": "my-ftp-user",
    "password_env": "MY_FSP_FTP_PASSWORD",
    "path": "/uploads/payments"
  }
}
```

- `protocol`: `sftp` (default) or `ftp`.
- `host`: server hostname (or `url`).
- `port`: usually `22` for SFTP, `21` for FTP.
- `path`: remote folder; default `.`.
- Uploaded file name: `payment_instruction_<remote_id|pk>.csv`.

Connection settings come from the resolved export configuration; the separate
Western Union FTP settings (`FTP_WESTERN_UNION_*`) are not used.

#### FTP credentials

Prefer `password_env` over `password`. `password_env` names a Django setting
(normally loaded from an environment variable), so the secret is not stored in the
database and not shown in the admin:

```bash
export MY_FSP_FTP_PASSWORD="the-real-password"
```

The setting must be available to the Django process (for example via `.env`/`.envrc`,
or by adding it to `OPTIONAL` in `src/hope_payment_gateway/config/__init__.py` when
needed). If `password_env` is set but the referenced setting is empty, the export
fails with an explicit error.

A literal `password` is still accepted for backward compatibility, but it is stored
in plain text in FSP configuration and visible to admin users.

## Processing

File-based FSP strategies support asynchronous processing:

- `strategy.process(instruction)` queues an `AsyncJob`.
- The job runs `process_payment_instruction(payment_instruction_id)`, which calls
  `strategy.execute(instruction)`.
- For file-export handlers, `execute()` renders the export, delivers it, and
  transitions the instruction `READY -> PROCESSED`.

### Admin Process button

The Payment Instruction admin **Process** button is visible when the instruction is
`READY` and the FSP strategy supports `process()`. It queues an async job.

### Celery tasks

- `hope_payment_gateway.apps.gateway.tasks.email_export_send_task` — queues
  processing for READY/active instructions whose FSP strategy is `EmailExportProcessor`.
- `hope_payment_gateway.apps.gateway.tasks.ftp_export_send_task` — queues
  processing for READY/active instructions whose FSP strategy is `FTPExportProcessor`.

## REST: download and email_me

```text
GET  /api/rest/payment_instructions/{remote_id}/download/
POST /api/rest/payment_instructions/{remote_id}/email_me/
```

Neither endpoint streams the file. Both schedule an asynchronous job that renders the
CSV and emails it to the requesting user. They share the same behaviour; `email_me`
exists as an explicit `POST` action.

### Authentication and permissions

- The request must be authenticated with a token (`Authorization: Token <token>`).
- The authenticated user must have an email address; otherwise the request is rejected
  with `400`.
- `download` requires the read grant (`API_READ_ONLY`).
- `email_me` requires `API_PLAN_MANAGE`.

### Flow

1. The instruction is resolved by `remote_id`.
2. `selected_export` resolves the export template.
3. An `AsyncJob` (`STANDARD_TASK`) is created for
   `export_payment_instruction_to_email`, capturing the instruction primary key and the
   requester's email as `send_to`.
4. The job renders every Payment Record of the instruction using the template's
   `query`, writes the CSV and emails it to the requesting user.

### Responses

| Status | Body | When |
| --- | --- | --- |
| `202` | `{"message": "Export scheduled", "job_id": <id>}` | Export accepted and queued |
| `400` | `{"status_error": "No template found"}` | No `ExportTemplate` matches the instruction |
| `400` | `{"status_error": "User email is required"}` | The authenticated user has no email |
| `404` | — | No Payment Instruction with the given `remote_id` |

### Examples

```bash
curl -X GET \
  -H "Authorization: Token <token>" \
  https://<host>/api/rest/payment_instructions/edd92c3b-797f-4008-b412-3c064e4a5d6e/download/
```

```bash
curl -X POST \
  -H "Authorization: Token <token>" \
  https://<host>/api/rest/payment_instructions/edd92c3b-797f-4008-b412-3c064e4a5d6e/email_me/
```

```json
{
  "message": "Export scheduled",
  "job_id": 42
}
```

## Admin: export as template

The `PaymentRecordAdmin` changelist exposes the **Export as Template** action
(permission `gateway.adminactions_export`).

1. Select one or more Payment Records and pick **Export as Template**.
2. Edit columns (one per line in `Header#{{ obj.xxx }}` format) and CSV options.
3. Submit to download the CSV (`payment_records.csv`).

`PaymentInstructionAdmin` also offers a per-instruction **Export** button
(permission `gateway.can_export_records`) that pre-fills the form from the
instruction's `selected_export` and exports all of its records.

## Troubleshooting

- **"No template found"**: create/fix an `ExportTemplate` for the instruction's
  FSP/delivery mechanism/office/country, or set the instruction's forced `export` FK.
- **"User email is required"**: update the requesting user's email address.
- **Job never arrives**: check `AsyncJob` status and worker logs; missing template
  raises `ValueError("No template found")` inside the job.
- **No FTP password found in setting ...**: `password_env` is set but the referenced
  Django setting/env var is empty or missing.
- **Empty CSV**: verify `query` references valid `PaymentRecord` fields and the
  instruction has records.
- **Encoding/quoting issues**: adjust `delimiter`, `quotechar`, `quoting`, `escapechar`
  on the `ExportTemplate`.
