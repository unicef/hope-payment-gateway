import collections
import csv
import datetime as dt
import io
import itertools
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from adminactions.api import Echo, csv_options_default
from django.conf import settings
from django.http import HttpResponse, StreamingHttpResponse
from django.template import Context, Template
from django.utils import dateformat
from django.utils.encoding import smart_str
from django.utils.timezone import get_default_timezone

from hope_payment_gateway.apps.gateway.templatetags.payment import clean_value

if TYPE_CHECKING:  # pragma: no cover
    from hope_payment_gateway.apps.gateway.models import ExportTemplate, PaymentInstruction


@dataclass(frozen=True)
class ExportFile:
    """A rendered export file ready to be delivered by an export processor."""

    filename: str
    content: str
    content_type: str = "text/csv"


def export_as_template_impl(  # noqa
    queryset: Any,
    fields: list[str] | None = None,
    header: Any = None,
    filename: str | None = None,
    options: dict[str, Any] | None = None,
    out: Any = None,
    modeladmin: Any = None,
) -> Any:
    """Export a queryset as csv from a queryset with the given fields.

    :param queryset: queryset to export
    :param fields: list of fields names to export. None for all fields
    :param header: if True, the exported file will have the first row as column names
    :param filename: name of the filename
    :param options: CSVOptions() instance or none
    :param: out: object that implements File protocol. HttpResponse if None.

    :return: HttpResponse instance
    """
    streaming_enabled = getattr(settings, "ADMINACTIONS_STREAM_CSV", False)
    if out is None:
        if streaming_enabled:
            response_class = StreamingHttpResponse
        else:
            response_class = HttpResponse

        if filename is None:
            filename = "%s.csv" % queryset.model._meta.verbose_name_plural.lower().replace(" ", "_")

        response = response_class(content_type="text/csv")
        response["Content-Disposition"] = ('attachment;filename="%s"' % filename).encode("us-ascii", "replace")
    else:
        response = out

    config = csv_options_default.copy()
    if options:
        config.update(options)

    templates = [Template(template) for template in (fields or [])]
    buffer_object = Echo() if streaming_enabled else response

    dialect = config.get("dialect", None)
    if dialect is not None:
        writer = csv.writer(buffer_object, dialect=dialect)  # type: ignore[arg-type]
    else:
        writer = csv.writer(
            buffer_object,
            escapechar=config["escapechar"],  # type: ignore[arg-type]
            delimiter=str(config["delimiter"]),
            quotechar=str(config["quotechar"]),
            quoting=int(config["quoting"]),  # type: ignore[arg-type]
        )

    settingstime_zone = get_default_timezone()

    def yield_header() -> Iterator[Any]:
        if bool(header):
            if isinstance(header, Iterable):
                yield writer.writerow([clean_value(hd) for hd in header])
            else:
                yield writer.writerow([clean_value(fd) for fd in (fields or [])])
        yield ""

    def yield_rows() -> Iterator[Any]:
        for obj in queryset:
            row = []
            context = Context({"obj": obj})
            for template in templates:
                value = template.render(context)
                if isinstance(value, dt.datetime):  # pragma: no cover
                    try:
                        value = dateformat.format(
                            value.astimezone(settingstime_zone),
                            config["datetime_format"],
                        )
                    except ValueError:
                        # astimezone() cannot be applied to a naive datetime
                        value = dateformat.format(value, config["datetime_format"])
                elif isinstance(value, dt.date):  # pragma: no cover
                    value = dateformat.format(value, config["date_format"])
                elif isinstance(value, dt.time):  # pragma: no cover
                    value = dateformat.format(value, config["time_format"])
                row.append(smart_str(value))
            yield writer.writerow(row)

    if streaming_enabled:
        content_attr = "content" if (StreamingHttpResponse is HttpResponse) else "streaming_content"  # type: ignore[comparison-overlap]
        setattr(response, content_attr, itertools.chain(yield_header(), yield_rows()))
    else:
        collections.deque(itertools.chain(yield_header(), yield_rows()), maxlen=0)

    return response


def split_template_query(query: str) -> tuple[list[str], list[str]]:
    """Split an ``ExportTemplate.query`` into header labels and column expressions.

    Each line is ``Header#{{ obj.field }}``. Lines without ``#`` use the
    expression itself as header, matching the admin export form behaviour.
    """
    headers: list[str] = []
    columns: list[str] = []
    for line in query.splitlines():
        header, separator, column = line.partition("#")
        headers.append(header)
        columns.append(column if separator else header)
    return headers, columns


def render_export_file(instruction: PaymentInstruction, template: ExportTemplate) -> ExportFile:
    """Render a payment instruction using its export template into a CSV file."""
    out = io.StringIO()
    headers, columns = split_template_query(template.query)
    options: dict[str, Any] = {
        "delimiter": template.delimiter,
        "quotechar": template.quotechar,
        "quoting": template.quoting,
        "escapechar": template.escapechar or None,
    }
    export_as_template_impl(
        instruction.records.all(),
        columns,
        header=headers if template.header else None,
        options=options,
        out=out,
    )
    filename = f"payment_instruction_{instruction.remote_id or instruction.pk}.csv"
    return ExportFile(filename=filename, content=out.getvalue())


def process_export(
    instruction: PaymentInstruction,
    template: ExportTemplate | None = None,
    **options: Any,
) -> ExportFile:
    """Render and deliver an export using the FSP's file-export strategy.

    The processor is resolved from ``instruction.fsp.strategy``. When the FSP
    strategy is not a file-export processor, falls back to
    :class:`~hope_payment_gateway.apps.gateway.processors.EmailExportProcessor`.
    """
    template = template or instruction.selected_export
    if not template:
        raise ValueError("No template found")

    from hope_payment_gateway.apps.gateway.processors import get_export_processor  # noqa: PLC0415

    return get_export_processor(instruction).export(instruction, template=template, **options)
