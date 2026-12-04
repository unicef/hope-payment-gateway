# Export

Each Payment Instruction is exported according to an `ExportTemplate`. The template
describes how to turn the instruction's Payment Records into a CSV file. The same
engine backs two different entry points:

- the **`export_as_template`** admin action (and the per-instruction **Export** button)
- the **`GET /api/rest/payment_instructions/{remote_id}/download/`** and
  **`POST /api/rest/payment_instructions/{remote_id}/email_me/`** REST endpoints

## ExportTemplate

An `ExportTemplate` is bound to an FSP and, optionally, a delivery mechanism,
office and country:

| Field | Description |
| --- | --- |
| `fsp` | Financial Service Provider the template applies to (required) |
| `delivery_mechanism` | Delivery mechanism the template applies to (required) |
| `office` | Office the template applies to (optional; `NULL` = not office-bound) |
| `country` | Country the template applies to (optional) |
| `config_key` | Arbitrary identifier for the template (unique per FSP) |
| `strategy` | Optional export strategy registered in `export_registry` |
| `query` | One line per column, see [Query format](#query-format) |
| `header` | Whether a header row is written (`True` by default) |
| `delimiter` | CSV delimiter (`,` by default) |
| `quotechar` | CSV quote character (`'` by default) |
| `quoting` | CSV quoting strategy: All, Minimal, None or Non Numeric (`All` by default) |
| `escapechar` | CSV escape character (empty by default) |

### How a template is selected

`PaymentInstruction.selected_export` resolves the template for an instruction:

1. If the instruction has a forced `export` FK set, that template is used.
2. Otherwise the **first** `ExportTemplate` matching the instruction's `fsp`,
   `delivery_mechanism`, `office` and `country` is used, preferring templates
   that are not office-bound (office `NULL` last, i.e. `ORDER BY office ASC NULLS LAST`).

If no template matches, export fails with "No template found".

### Export processors (`strategy`)

`strategy` selects how the rendered file is delivered when `process_export` is
used (for example from a custom job or integration). Two processors are
registered in `export_registry`:

| Processor | Delivery |
| --- | --- |
| `EmailExportProcessor` | Emails the CSV as an attachment |
| `FTPExportProcessor` | Uploads the CSV over SFTP (default) or FTP |

When no strategy is selected, the export falls back to `EmailExportProcessor`
so existing templates keep working.

The REST `download` and `email_me` endpoints are email-only and always use
`EmailExportProcessor`, regardless of the template's `strategy`.

Processor settings are read from the FSP `configuration` JSON. Country and
delivery-mechanism specific `FinancialServiceProviderConfig` values override
the base FSP configuration.

**Email processor**

```json
{
  "email": {
    "to": ["fsp@example.com"],
    "cc": [],
    "bcc": [],
    "subject": "Payment instruction export",
    "body": "Please find the requested payment instruction export attached.",
    "from_email": "gateway@example.com"
  }
}
```

`to` accepts a list or a comma-separated string. A recipient passed by the
caller (for example the requesting user from the `download`/`email_me`
endpoints) takes precedence over the configured `to`.

**FTP processor**

```json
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
```

`protocol` is `sftp` (default) or `ftp`. All connection settings are read from
the retrieved export configuration; the separate Western Union FTP settings
(`FTP_WESTERN_UNION_*`) are not used here. The uploaded file is named
`payment_instruction_<remote_id|pk>.csv` and is placed under `path`.

#### FTP credentials

Prefer `password_env` over `password`. `password_env` is the name of a Django
setting, normally populated from an environment variable, so the secret is
never stored in the database and never rendered in the admin:

```bash
export FTP_EXAMPLE_PASSWORD="the-real-secret"
```

```json
{
  "ftp": {
    "host": "ftp.example.com",
    "username": "user",
    "password_env": "FTP_EXAMPLE_PASSWORD"
  }
}
```

The setting must be available on the Django process, for example by adding it
to `.env`/`.envrc` or to `OPTIONAL` in
`src/hope_payment_gateway/config/__init__.py` if it is not read automatically.
If `password_env` is set but the referenced setting is empty, the export fails
with an explicit error instead of silently connecting without a password.

A literal `password` is still accepted for backward compatibility, but it is
stored in plain text in `FinancialServiceProvider.configuration` and is visible
to anyone who can edit the FSP in the admin. To migrate, move the value to an
environment variable and replace `password` with `password_env` in the admin.

### Query format

Each line of `query` is a Django template that is rendered against a single
Payment Record as `{{ obj }}`. The line is split on the first `#`: the part
before `#` becomes the column header, the part after `#` becomes the Django
template.

Example:

```
Record Code#{{ obj.record_code }}
Message#{{ obj.message }}
Amount#{{ obj.payout_amount }}
FSP#{{ obj.parent.fsp.name }}
Status#{{ obj.status }}
```

Render values are coerced to strings. `date`, `time` and `datetime` values are
formatted using the configured date/time formats (`DATETIME_FORMAT`, `DATE_FORMAT`,
`TIME_FORMAT`).

When the template is driven by a list of expressions without explicit headers,
header labels are derived from the expressions and cleaned
(`{{ obj.record_code }}` becomes `record code`).

Tips:

- Use `{{ obj.parent.xxx }}` to reach fields on the parent Payment Instruction
  (e.g. `{{ obj.parent.fsp.name }}`, `{{ obj.parent.external_code }}`).
- Keep one column per line; blank lines produce empty columns.
- Test the template from the admin **Export** button before relying on the REST
  endpoint, since both use the same engine.

## Admin: `export_as_template`

The `PaymentRecordAdmin` changelist exposes the **Export as Template** action
(permission `gateway.adminactions_export`).

Workflow:

1. Select one or more Payment Records on the changelist and pick
   **Export as Template**.
2. The action form lets you edit the columns (one per line in
   `Header#{{ obj.xxx }}` format) and the CSV options (delimiter, quotechar,
   quoting, escapechar).
3. On submit, the CSV is returned as an attachment (`text/csv`), named
   `payment_records.csv` by default.

`PaymentInstructionAdmin` also offers a per-instruction **Export** button
(permission `gateway.can_export_records`) that pre-fills the form from the
instruction's `selected_export` and exports all of its records.

## REST: download and email_me

```
GET  /api/rest/payment_instructions/{remote_id}/download/
POST /api/rest/payment_instructions/{remote_id}/email_me/
```

Neither endpoint streams the file. Both schedule an asynchronous job that
renders the CSV and emails it to the requesting user. They share the same
behaviour; `email_me` exists as an explicit `POST` action.

### Authentication and permissions

- The request must be authenticated with a token
  (`Authorization: Token <token>`).
- The authenticated user must have an email address; otherwise the request is
  rejected with `400`.
- `download` requires the read grant (`API_READ_ONLY`).
- `email_me` requires `API_PLAN_MANAGE`.
- The token must carry the grants needed to read/manage payment instructions.

### Flow

1. The instruction is resolved by `remote_id` (any string, e.g. a UUID such as
   `edd92c3b-797f-4008-b412-3c064e4a5d6e`).
2. `selected_export` resolves the export template (see above).
3. An `AsyncJob` (type `STANDARD_TASK`) is created for
   `export_payment_instruction_to_email`, capturing the instruction primary key
   and the requester's email as `send_to`.
4. The job is queued and runs in the background: it renders every Payment Record
   of the instruction using the template's `query`, writes the CSV and emails it
   to the requesting user.

### Responses

| Status | Body | When |
| --- | --- | --- |
| `202` | `{"message": "Export scheduled", "job_id": <id>}` | Export accepted and queued |
| `400` | `{"status_error": "No template found"}` | No `ExportTemplate` matches the instruction |
| `400` | `{"status_error": "User email is required"}` | The authenticated user has no email |
| `404` | — | No Payment Instruction with the given `remote_id` |

### How to use

1. Make sure the Payment Instruction has at least one matching `ExportTemplate`
   (forced via the `export` field or matching FSP/delivery mechanism/office/country).
2. Authenticate with a token whose user has an email address.
3. Issue a `GET` request to the instruction's `download` endpoint using its
   `remote_id`:

   ```
   curl -X GET \
     -H "Authorization: Token <token>" \
     https://<host>/api/rest/payment_instructions/edd92c3b-797f-4008-b412-3c064e4a5d6e/download/
   ```

   Or use the explicit `email_me` action:

   ```
   curl -X POST \
     -H "Authorization: Token <token>" \
     https://<host>/api/rest/payment_instructions/edd92c3b-797f-4008-b412-3c064e4a5d6e/email_me/
   ```

4. Read the `job_id` from the `202` response and track the asynchronous job
   (via the `AsyncJob` admin/API). The rendered CSV
   (`payment_instruction_{remote_id or pk}.csv`) is emailed to the requesting
   user once the job finishes.

   ```json
   {
     "message": "Export scheduled",
     "job_id": 42
   }
   ```

### Tracking and Troubleshooting

- **"No template found"**: create or fix an `ExportTemplate` for the
  instruction's FSP/delivery mechanism/office/country, or set the instruction's
  forced `export` FK.
- **"User email is required"**: update the requesting user's email address.
- **Job never arrives**: check the `AsyncJob` status (Celery task
  `hope_payment_gateway.apps.core.tasks.sync_job_task`) and the worker logs; a
  missing template raises `ValueError("No template found")` inside the job.
- **Empty CSV**: verify the template's `query` references valid fields on
  `PaymentRecord` (and `parent` for instruction-level fields) and that the
  instruction actually has records.
- **Encoding/quoting issues**: adjust `delimiter`, `quotechar`, `quoting` and
  `escapechar` on the `ExportTemplate` (or via the admin form) and re-run.
yment_gateway.apps.gateway.models.PaymentInstruction.selected_export`
