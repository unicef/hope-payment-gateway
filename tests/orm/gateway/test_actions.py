from datetime import datetime, date, time
from unittest.mock import patch, MagicMock

import pytest
from constance.test import override_config
from django.conf import settings
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse, StreamingHttpResponse, QueryDict
from django.urls import reverse
from factories import (
    CountryFactory,
    DeliveryMechanismFactory,
    ExportTemplateFactory,
    OfficeFactory,
    PaymentInstructionFactory,
    PaymentRecordFactory,
    FinancialServiceProviderFactory,
)
from hope_payment_gateway.apps.gateway.actions import (
    TemplateExportForm,
    cancel_payment_records,
    export_as_template_impl,
    export_as_template,
    export_payment_instruction_to_email,
    moneygram_update_status,
    moneygram_refund,
    process_payment_instruction,
    western_union_update_status_action,
)
from django.contrib.admin.sites import AdminSite
from hope_payment_gateway.apps.fsp.western_union.tasks import western_union_update_status
from hope_payment_gateway.apps.gateway.admin.base import (
    PaymentInstructionAdmin,
    PaymentRecordAdmin,
)
from hope_payment_gateway.apps.gateway.models import (
    AsyncJob,
    PaymentRecord,
    PaymentInstruction,
    PaymentRecordState,
)
from hope_payment_gateway.apps.gateway.tasks import cancel_records
from csv import excel_tab
from strategy_field.utils import fqn


@pytest.fixture
def request_with_messages(request_factory):
    request = request_factory.post("/")
    middleware = SessionMiddleware(lambda r: None)
    middleware.process_request(request)
    middleware = MessageMiddleware(lambda r: None)
    middleware.process_request(request)
    return request


@pytest.fixture
def mock_messages():
    with (
        patch("django.contrib.messages.info") as mock_info,
        patch("django.contrib.messages.error") as mock_error,
        patch("django.contrib.messages.warning") as mock_warning,
        patch("django.contrib.messages.success") as mock_success,
    ):
        yield {"info": mock_info, "error": mock_error, "warning": mock_warning, "success": mock_success}


@pytest.fixture
def sample_queryset():
    records = PaymentRecordFactory.create_batch(2)
    return PaymentRecord.objects.filter(id__in=[r.id for r in records])


@pytest.fixture
def request_with_data(request_with_messages, admin_user):
    request_with_messages.user = admin_user
    post_data = QueryDict(mutable=True)
    post_data.update(
        {
            "action": "export_as_template",
            "_selected_action": ["1", "2"],
            "columns": "Record Code#record_code\r\nMessage#message",
            "delimiter": ",",
            "quotechar": '"',
            "quoting": "0",
            "escapechar": "\\",
            "apply": "Export",
        }
    )
    request_with_messages.POST = post_data
    return request_with_messages


@pytest.fixture
def fsp_for_admin_test():
    return FinancialServiceProviderFactory.create(name="Test FSP")


@pytest.fixture
def pi_for_admin_test(fsp_for_admin_test):
    return PaymentInstructionFactory.create(fsp=fsp_for_admin_test)


@pytest.fixture
def pr_for_admin_test(pi_for_admin_test):
    return PaymentRecordFactory.create(parent=pi_for_admin_test)


@pytest.fixture
def pi_with_template():
    fsp = FinancialServiceProviderFactory.create()
    dm = DeliveryMechanismFactory.create()
    office = OfficeFactory.create()
    country = CountryFactory.create()
    return PaymentInstructionFactory.create(fsp=fsp, delivery_mechanism=dm, office=office, country=country)


@pytest.fixture
def export_template_for_pi(pi_with_template):
    return ExportTemplateFactory.create(
        fsp=pi_with_template.fsp,
        delivery_mechanism=pi_with_template.delivery_mechanism,
        office=pi_with_template.office,
        country=pi_with_template.country,
        query="obj.remote_id",
    )


@pytest.fixture
def instruction_with_records():
    fsp = FinancialServiceProviderFactory.create()
    dm = DeliveryMechanismFactory.create()
    office = OfficeFactory.create()
    country = CountryFactory.create()
    ExportTemplateFactory.create(
        fsp=fsp,
        delivery_mechanism=dm,
        office=office,
        country=country,
        query="{{ obj.record_code }}\n{{ obj.remote_id }}",
    )
    instruction = PaymentInstructionFactory.create(
        fsp=fsp,
        delivery_mechanism=dm,
        office=office,
        country=country,
    )
    PaymentRecordFactory.create(parent=instruction, record_code="REC-001", remote_id="PR-001")
    return instruction


@pytest.fixture
def bare_instruction():
    return PaymentInstructionFactory.create()


@pytest.fixture(
    params=[
        ("datetime", datetime(2023, 1, 1, 12, 0), "Y-m-d H:i:s"),
        ("date", date(2023, 1, 1), "Y-m-d"),
        ("time", time(12, 0), "H:i:s"),
    ]
)
def formatted_record(request):
    _, field_value, expected_format = request.param
    record = PaymentRecordFactory.create(record_code=field_value)
    queryset = PaymentRecord.objects.filter(id=record.id)
    return queryset, expected_format


@pytest.fixture
def payment_records_for_export():
    return PaymentRecordFactory.create_batch(2)


@pytest.fixture
def wu_records(wu):
    return PaymentRecordFactory.create_batch(2, parent__fsp=wu, auth_code="1234567890")


@pytest.fixture
def mg_records(mg):
    return PaymentRecordFactory.create_batch(2, parent__fsp=mg)


@pytest.fixture
def mg_records_with_code(mg):
    return PaymentRecordFactory.create_batch(2, parent__fsp=mg, fsp_code="TEST123")


@pytest.fixture
def refund_request_with_permission(request_with_messages, mg_records_with_code):
    post_data = QueryDict(mutable=True)
    post_data.update(
        {
            "action": "moneygram_refund",
            "_selected_action": [str(r.id) for r in mg_records_with_code],
            "select_across": "0",
            "apply": "1",
            "reason": "test_reason",
        }
    )
    request_with_messages.POST = post_data
    request_with_messages.user = MagicMock()
    request_with_messages.user.has_perm.return_value = True
    return request_with_messages


@pytest.fixture
def refund_request_without_permission(request_with_messages, mg_records_with_code):
    post_data = QueryDict(mutable=True)
    post_data.update(
        {
            "action": "moneygram_refund",
            "_selected_action": [str(r.id) for r in mg_records_with_code],
            "select_across": "0",
            "apply": "1",
            "reason": "test_reason",
        }
    )
    request_with_messages.POST = post_data
    request_with_messages.user = MagicMock()
    request_with_messages.user.has_perm.return_value = False
    return request_with_messages


@pytest.fixture
def refund_request_invalid_form(request_with_messages, mg_records_with_code):
    post_data = QueryDict(mutable=True)
    post_data.update(
        {
            "action": "moneygram_refund",
            "_selected_action": [str(r.id) for r in mg_records_with_code],
            "select_across": "0",
        }
    )
    request_with_messages.POST = post_data
    request_with_messages.user = MagicMock()
    request_with_messages.user.has_perm.return_value = True
    return request_with_messages


@pytest.fixture
def cancel_request_with_permission(request_with_messages, admin_user):
    request_with_messages.user = admin_user
    return request_with_messages


@pytest.fixture
def cancel_request_without_permission(request_with_messages):
    request_with_messages.user = MagicMock()
    request_with_messages.user.has_perm.return_value = False
    return request_with_messages


@pytest.fixture
def transferred_records():
    return PaymentRecordFactory.create_batch(2, status=PaymentRecordState.TRANSFERRED_TO_FSP)


@pytest.fixture
def non_transferred_records():
    return [
        PaymentRecordFactory.create(status=PaymentRecordState.PENDING),
        PaymentRecordFactory.create(status=PaymentRecordState.CANCELLED),
        PaymentRecordFactory.create(status=PaymentRecordState.TRANSFERRED_TO_BENEFICIARY),
    ]


@pytest.mark.parametrize(
    ("input_data", "expected_headers", "expected_columns"),
    [
        ("Name#name\r\nAmount#amount\r\nDate#date", ["Name", "Amount", "Date"], ["name", "amount", "date"]),
        ("Single#field", ["Single"], ["field"]),
        ("Empty#\r\nValue#test", ["Empty", "Value"], ["", "test"]),
    ],
)
def test_template_export_form_clean_method(input_data, expected_headers, expected_columns):
    form_data = {
        "columns": input_data,
        "header": "",
        "select_across": "0",
        "action": "export_as_template",
        "_selected_action": "1,2,3",
        "delimiter": ",",
        "quotechar": '"',
        "quoting": "0",
        "escapechar": "\\",
    }
    form = TemplateExportForm(data=form_data)
    assert form.is_valid()
    cleaned_data = form.cleaned_data
    assert cleaned_data["header"] == expected_headers
    assert cleaned_data["columns"] == expected_columns


@pytest.mark.django_db
def test_basic_export(sample_queryset):
    fields = ["{{ obj.record_code }}", "{{ obj.message }}"]
    header = ["Record Code", "Message"]

    response = export_as_template_impl(queryset=sample_queryset, fields=fields, header=header, filename="test.csv")

    assert isinstance(response, HttpResponse)
    assert response["Content-Type"] == "text/csv"
    assert "test.csv" in response["Content-Disposition"]


@pytest.mark.parametrize("streaming_enabled", [True, False])
@pytest.mark.django_db
def test_streaming_export(sample_queryset, streaming_enabled):
    settings.ADMINACTIONS_STREAM_CSV = streaming_enabled
    fields = ["{{ obj.record_code }}"]

    response = export_as_template_impl(
        queryset=sample_queryset, fields=fields, out=None if streaming_enabled else HttpResponse()
    )

    expected_class = StreamingHttpResponse if streaming_enabled else HttpResponse
    assert isinstance(response, expected_class)
    settings.ADMINACTIONS_STREAM_CSV = False


@pytest.mark.django_db
def test_with_custom_options(sample_queryset):
    options = {"delimiter": ";", "quotechar": "'", "quoting": 1, "escapechar": "\\"}

    response = export_as_template_impl(queryset=sample_queryset, fields=["{{ obj.record_code }}"], options=options)

    assert isinstance(response, HttpResponse)


@pytest.mark.django_db
def test_datetime_formatting(formatted_record):
    queryset, expected_format = formatted_record
    fields = ["{{ obj.record_code }}"]

    response = export_as_template_impl(queryset=queryset, fields=fields, options={"datetime_format": expected_format})

    assert isinstance(response, HttpResponse)


@pytest.mark.django_db
def test_with_custom_dialect(sample_queryset):
    fields = ["{{ obj.record_code }}", "{{ obj.message }}"]
    header = ["Record Code", "Message"]

    response = export_as_template_impl(
        queryset=sample_queryset, fields=fields, header=header, options={"dialect": excel_tab}
    )

    assert isinstance(response, HttpResponse)
    content = response.content.decode()
    assert "\t" in content


@pytest.mark.django_db
def test_header_generation(sample_queryset):
    fields = ["{{ obj.record_code }}", "{{ obj.message }}"]
    header = ["Record Code", "Message"]

    response = export_as_template_impl(
        queryset=sample_queryset,
        fields=fields,
        header=header,
        options={"delimiter": ",", "quotechar": '"', "quoting": 0, "escapechar": "\\"},
    )

    content = response.content.decode()
    lines = content.split("\n")
    assert lines[0].rstrip("\r") == "Record Code,Message"


@pytest.mark.django_db
def test_header_generation_without_header(sample_queryset):
    fields = ["{{ obj.record_code }}", "{{ obj.message }}"]

    response = export_as_template_impl(
        queryset=sample_queryset,
        fields=fields,
        header=True,
        options={"delimiter": ",", "quotechar": '"', "quoting": 0, "escapechar": "\\"},
    )

    content = response.content.decode()
    lines = content.split("\n")
    assert lines[0].strip() == "record code ,  message"


@pytest.mark.django_db
def test_export_with_valid_form(modeladmin, request_with_data, payment_records_for_export):
    queryset = PaymentRecord.objects.filter(id__in=[r.id for r in payment_records_for_export])

    with patch("hope_payment_gateway.apps.gateway.actions.export_as_template_impl") as mock_impl:
        mock_response = HttpResponse()
        mock_response.status_code = 200
        mock_impl.return_value = mock_response
        with patch("hope_payment_gateway.apps.gateway.actions.TemplateExportForm") as mock_form:
            mock_form.return_value.is_valid.return_value = True
            mock_form.return_value.cleaned_data = {
                "header": ["Record Code", "Message"],
                "columns": ["{{ obj.record_code }}", "{{ obj.message }}"],
            }
            response = export_as_template(modeladmin, request_with_data, queryset)

            assert response.status_code == 200
            mock_impl.assert_called_once()
            call_kwargs = mock_impl.call_args[1]
            assert call_kwargs["fields"] == ["{{ obj.record_code }}", "{{ obj.message }}"]
            assert call_kwargs["header"] == ["Record Code", "Message"]
            assert isinstance(call_kwargs["options"], dict)
            assert call_kwargs["options"]["header"] == ["Record Code", "Message"]
            assert call_kwargs["options"]["columns"] == ["{{ obj.record_code }}", "{{ obj.message }}"]
            assert call_kwargs["modeladmin"] == modeladmin


@pytest.mark.django_db
def test_export_with_custom_form_class(modeladmin, request_with_data, payment_records_for_export):
    class CustomForm(TemplateExportForm):
        pass

    modeladmin.get_template_export_form = MagicMock(return_value=CustomForm)
    queryset = PaymentRecord.objects.filter(id__in=[r.id for r in payment_records_for_export])

    with patch("hope_payment_gateway.apps.gateway.actions.export_as_template_impl") as mock_impl:
        mock_response = HttpResponse()
        mock_response.status_code = 200
        mock_impl.return_value = mock_response
        with patch("hope_payment_gateway.apps.gateway.actions.TemplateExportForm") as mock_form:
            mock_form.return_value.is_valid.return_value = True
            mock_form.return_value.cleaned_data = {
                "header": ["Record Code", "Message"],
                "columns": ["{{ obj.record_code }}", "{{ obj.message }}"],
            }
            response = export_as_template(modeladmin, request_with_data, queryset)

            assert response.status_code == 200
            modeladmin.get_template_export_form.assert_called_once_with(request_with_data, "csv")


@pytest.mark.django_db
def test_export_with_invalid_form(modeladmin, request_with_data):
    post_data = QueryDict(mutable=True)
    post_data.update(
        {
            "action": "export_as_template",
            "_selected_action": ["1", "2"],
            "columns": "",
            "delimiter": ",",
            "quotechar": '"',
            "quoting": "0",
            "escapechar": "\\",
            "apply": "Export",
        }
    )
    request_with_data.POST = post_data
    queryset = PaymentRecord.objects.none()

    with patch("hope_payment_gateway.apps.gateway.actions.export_as_template_impl") as mock_impl:
        with patch("hope_payment_gateway.apps.gateway.actions.TemplateExportForm") as mock_form:
            mock_form.return_value.is_valid.return_value = False
            response = export_as_template(modeladmin, request_with_data, queryset)

            assert response.status_code == 200
            mock_impl.assert_not_called()


@pytest.mark.django_db
def test_export_with_empty_queryset(modeladmin, request_with_data):
    queryset = PaymentRecord.objects.none()

    with patch("hope_payment_gateway.apps.gateway.actions.export_as_template_impl") as mock_impl:
        with patch("hope_payment_gateway.apps.gateway.actions.TemplateExportForm") as mock_form:
            mock_form.return_value.is_valid.return_value = True
            mock_form.return_value.cleaned_data = {
                "header": ["Record Code", "Message"],
                "columns": ["{{ obj.record_code }}", "{{ obj.message }}"],
            }
            with patch("hope_payment_gateway.apps.gateway.actions.base_export") as mock_base_export:
                mock_response = HttpResponse()
                mock_response.status_code = 200
                mock_response.content = b"No records selected"
                mock_base_export.return_value = mock_response
                response = export_as_template(modeladmin, request_with_data, queryset)

                assert response.status_code == 200
                mock_impl.assert_not_called()
                assert "No records selected" in response.content.decode()


@pytest.mark.django_db
def test_export_with_custom_template(modeladmin, request_with_data, payment_records_for_export):
    modeladmin.get_template_export_form = MagicMock(return_value=None)
    queryset = PaymentRecord.objects.filter(id__in=[r.id for r in payment_records_for_export])

    with patch("hope_payment_gateway.apps.gateway.actions.export_as_template_impl") as mock_impl:
        mock_response = HttpResponse()
        mock_response.status_code = 200
        mock_impl.return_value = mock_response
        with patch("hope_payment_gateway.apps.gateway.actions.TemplateExportForm") as mock_form:
            mock_form.return_value.is_valid.return_value = True
            mock_form.return_value.cleaned_data = {
                "header": ["Record Code", "Message"],
                "columns": ["{{ obj.record_code }}", "{{ obj.message }}"],
            }
            with patch("hope_payment_gateway.apps.gateway.actions.base_export") as mock_base_export:
                mock_base_export.return_value = mock_response
                response = export_as_template(modeladmin, request_with_data, queryset)

                assert response.status_code == 200
                mock_base_export.assert_called_once()
                call_args = mock_base_export.call_args[0]
                call_kwargs = mock_base_export.call_args[1]

                assert call_args[0] == modeladmin
                assert call_args[1] == request_with_data
                assert call_args[2] == queryset
                assert call_kwargs["impl"]._mock_name == "export_as_template_impl"
                assert call_kwargs["name"] == "export_as_template"
                assert call_kwargs["action_short_description"] == export_as_template.short_description
                assert call_kwargs["title"] == "%s (%s)" % (
                    export_as_template.short_description.capitalize(),
                    modeladmin.opts.verbose_name_plural,
                )
                assert call_kwargs["template"] == "payment_instruction/export.html"
                assert call_kwargs["form_class"]._mock_name == "TemplateExportForm"


@override_config(WESTERN_UNION_VENDOR_NUMBER="12345")
@pytest.mark.django_db
@patch("hope_payment_gateway.apps.gateway.actions.AsyncJob.queue")
def test_western_union_update_status_action(mock_queue, request_with_data, wu_records, mock_messages):
    record_ids = [record.id for record in wu_records]
    queryset = PaymentRecord.objects.filter(id__in=record_ids)

    western_union_update_status_action(None, request_with_data, queryset)

    job = AsyncJob.objects.get()
    assert job.owner == request_with_data.user
    assert job.action == fqn(western_union_update_status)
    assert job.config == {"ids": record_ids}
    mock_queue.assert_called_once_with()
    mock_messages["info"].assert_called_once_with(
        request_with_data, "Scheduled Western Union status update for 2 record(s)"
    )


@override_config(WESTERN_UNION_VENDOR_NUMBER="12345")
@pytest.mark.django_db
@patch("hope_payment_gateway.apps.gateway.actions.AsyncJob.queue")
def test_western_union_update_status_action_skips_records_without_auth_code(
    mock_queue, request_with_data, wu, mock_messages
):
    with_auth_code = PaymentRecordFactory.create(parent__fsp=wu, auth_code="1234567890")
    without_auth_code = PaymentRecordFactory.create(parent__fsp=wu, auth_code=None)
    queryset = PaymentRecord.objects.filter(id__in=[with_auth_code.id, without_auth_code.id])

    western_union_update_status_action(None, request_with_data, queryset)

    job = AsyncJob.objects.get()
    assert job.config == {"ids": [with_auth_code.id]}
    mock_queue.assert_called_once_with()
    mock_messages["info"].assert_called_once_with(
        request_with_data, "Scheduled Western Union status update for 1 record(s)"
    )


@override_config(WESTERN_UNION_VENDOR_NUMBER="12345")
@pytest.mark.django_db
def test_western_union_update_status_action_no_permission(request_with_messages, user, wu_records, mock_messages):
    request_with_messages.user = user
    queryset = PaymentRecord.objects.filter(id__in=[record.id for record in wu_records])

    western_union_update_status_action(None, request_with_messages, queryset)

    assert AsyncJob.objects.count() == 0
    mock_messages["error"].assert_called_once_with(
        request_with_messages, "Sorry you do not have rights to execute this action"
    )


@override_config(MONEYGRAM_VENDOR_NUMBER="67890")
@pytest.mark.django_db
def test_moneygram_update_called(modeladmin, request_with_messages, mg_records):
    record_ids = [record.id for record in mg_records]
    queryset = PaymentRecord.objects.filter(id__in=record_ids).values_list("id", flat=True)

    with patch("hope_payment_gateway.apps.gateway.actions.moneygram_update") as mock_update:
        moneygram_update_status(modeladmin, request_with_messages, queryset)
        mock_update.assert_called_once()


@override_config(MONEYGRAM_VENDOR_NUMBER="67890")
@pytest.mark.django_db
def test_refund_with_permission(modeladmin, refund_request_with_permission, mg_records_with_code):
    queryset = PaymentRecord.objects.filter(id__in=[record.id for record in mg_records_with_code])

    with patch("hope_payment_gateway.apps.gateway.actions.moneygram_update") as mock_update:
        with patch("hope_payment_gateway.apps.gateway.actions.MoneyGramClient") as mock_client:
            with patch("hope_payment_gateway.apps.gateway.actions.RefundForm") as mock_form:
                mock_form.return_value.is_valid.return_value = True
                mock_form.return_value.cleaned_data = {"reason": "test_reason"}
                mock_client.return_value.refund.return_value = None
                response = moneygram_refund(modeladmin, refund_request_with_permission, queryset)

                mock_update.assert_called_once()

                assert mock_client.return_value.refund.call_count == len(mg_records_with_code)

                for record in mg_records_with_code:
                    record.refresh_from_db()
                    assert record.payload["refuse_reason_code"] == "test_reason"

                assert response.status_code == 302
                assert response.url == reverse("admin:gateway_paymentrecord_changelist")


@override_config(MONEYGRAM_VENDOR_NUMBER="67890")
@pytest.mark.django_db
def test_refund_without_permission(modeladmin, refund_request_without_permission, mg_records_with_code):
    queryset = PaymentRecord.objects.filter(id__in=[record.id for record in mg_records_with_code])

    with patch("hope_payment_gateway.apps.gateway.actions.moneygram_update") as mock_update:
        with patch("hope_payment_gateway.apps.gateway.actions.MoneyGramClient") as mock_client:
            response = moneygram_refund(modeladmin, refund_request_without_permission, queryset)

            mock_update.assert_called_once()

            mock_client.return_value.refund.assert_not_called()

            messages = list(refund_request_without_permission._messages)
            assert len(messages) == 1
            assert str(messages[0]) == "Sorry you do not have rights to execute this action"

            assert response is None


@override_config(MONEYGRAM_VENDOR_NUMBER="67890")
@pytest.mark.django_db
def test_refund_with_invalid_form(modeladmin, refund_request_invalid_form, mg_records_with_code):
    queryset = PaymentRecord.objects.filter(id__in=[record.id for record in mg_records_with_code])

    with patch("hope_payment_gateway.apps.gateway.actions.moneygram_update") as mock_update:
        with patch("hope_payment_gateway.apps.gateway.actions.MoneyGramClient") as mock_client:
            with patch("hope_payment_gateway.apps.gateway.actions.RefundForm") as mock_form:
                with patch("hope_payment_gateway.apps.gateway.actions.helpers") as mock_helpers:
                    with patch("hope_payment_gateway.apps.gateway.actions.render") as mock_render:
                        mock_form_instance = MagicMock()
                        mock_form_instance.is_valid.return_value = False
                        mock_form_instance.errors = {"reason": ["This field is required."]}
                        mock_form.return_value = mock_form_instance

                        mock_admin_form = MagicMock()
                        mock_helpers.AdminForm.return_value = mock_admin_form

                        modeladmin.get_fieldsets.return_value = []

                        modeladmin.admin_site.each_context.return_value = {}

                        mock_response = HttpResponse()
                        mock_response.status_code = 200
                        mock_render.return_value = mock_response

                        mock_update.return_value = None

                        response = moneygram_refund(modeladmin, refund_request_invalid_form, queryset)

                        mock_update.assert_called_once()

                        mock_client.return_value.refund.assert_not_called()

                        mock_form.assert_called_once()
                        call_args = mock_form.call_args[1]
                        assert "_validate" in call_args["initial"]
                        assert call_args["initial"]["_validate"] == 1
                        assert call_args["initial"]["select_across"] is False
                        assert call_args["initial"]["action"] == "moneygram_refund"

                        mock_helpers.AdminForm.assert_called_once_with(
                            mock_form_instance, [], {}, [], model_admin=modeladmin
                        )

                        mock_render.assert_called_once()
                        render_args = mock_render.call_args[0]
                        assert render_args[0] == refund_request_invalid_form
                        assert render_args[1] == "admin/gateway/refund.html"
                        assert "title" in render_args[2]
                        assert render_args[2]["title"] == "MoneyGram: Refund"
                        assert "form" in render_args[2]
                        assert render_args[2]["form"] == mock_form_instance
                        assert "selection" in render_args[2]
                        assert render_args[2]["selection"] == queryset
                        assert "adminform" in render_args[2]
                        assert render_args[2]["adminform"] == mock_admin_form

                        assert response.status_code == 200


@pytest.mark.django_db
def test_cancel_payment_records_without_permission(
    modeladmin, cancel_request_without_permission, transferred_records, mock_messages
):
    queryset = PaymentRecord.objects.filter(id__in=[record.id for record in transferred_records])

    response = cancel_payment_records(modeladmin, cancel_request_without_permission, queryset)

    assert response is None
    assert AsyncJob.objects.count() == 0
    mock_messages["error"].assert_called_once_with(
        cancel_request_without_permission, "Sorry you do not have rights to execute this action"
    )
    for record in transferred_records:
        record.refresh_from_db()
        assert record.status == PaymentRecordState.TRANSFERRED_TO_FSP


@pytest.mark.django_db
@patch("hope_payment_gateway.apps.gateway.actions.AsyncJob.queue")
def test_cancel_payment_records_schedules_async_job(
    mock_queue,
    modeladmin,
    cancel_request_with_permission,
    transferred_records,
    non_transferred_records,
    mock_messages,
):
    ids = [record.id for record in transferred_records + non_transferred_records]
    original_status = {record.id: record.status for record in transferred_records + non_transferred_records}
    queryset = PaymentRecord.objects.filter(id__in=ids)

    cancel_payment_records(modeladmin, cancel_request_with_permission, queryset)

    job = AsyncJob.objects.get()
    assert job.description == "Cancel payment records"
    assert job.type == AsyncJob.JobType.STANDARD_TASK
    assert job.owner == cancel_request_with_permission.user
    assert job.action == fqn(cancel_records)
    assert job.config == {"ids": [record.id for record in transferred_records]}
    mock_queue.assert_called_once_with()
    mock_messages["info"].assert_called_once_with(
        cancel_request_with_permission, "Scheduled cancellation of 2 record(s)"
    )
    for record in transferred_records + non_transferred_records:
        record.refresh_from_db()
        assert record.status == original_status[record.id]


@pytest.mark.django_db
@patch("hope_payment_gateway.apps.gateway.actions.AsyncJob.queue")
def test_cancel_payment_records_no_eligible(
    mock_queue,
    modeladmin,
    cancel_request_with_permission,
    non_transferred_records,
    mock_messages,
):
    id_list = [record.id for record in non_transferred_records]
    original_status = {record.id: record.status for record in non_transferred_records}
    queryset = PaymentRecord.objects.filter(id__in=id_list)

    cancel_payment_records(modeladmin, cancel_request_with_permission, queryset)

    job = AsyncJob.objects.get()
    assert job.config == {"ids": []}
    assert job.action == fqn(cancel_records)
    mock_queue.assert_called_once_with()
    mock_messages["info"].assert_called_once_with(
        cancel_request_with_permission, "Scheduled cancellation of 0 record(s)"
    )
    for record in non_transferred_records:
        record.refresh_from_db()
        assert record.status == original_status[record.id]


@pytest.mark.django_db
def test_payment_record_admin_fsp_method(fsp_for_admin_test, pi_for_admin_test, pr_for_admin_test):
    admin_site = AdminSite()
    pr_admin = PaymentRecordAdmin(PaymentRecord, admin_site)

    assert pr_admin.fsp(pr_for_admin_test) == "Test FSP"


@pytest.mark.django_db
def test_payment_instruction_admin_generate_records(
    rf, admin_user, mock_messages, pi_with_template, export_template_for_pi
):
    pi = pi_with_template
    template = export_template_for_pi

    admin_site = AdminSite()
    pi_admin = PaymentInstructionAdmin(PaymentInstruction, admin_site)

    request = rf.get("/")
    request.user = admin_user

    # We need to bypass admin_extra_buttons decorator wrapper if it's causing trouble
    # generate_records is decorated with @button
    func = pi_admin.generate_records
    if hasattr(func, "original_func"):
        func = func.original_func

    with (
        patch.object(pi_admin, "get_object") as mock_get_obj,
        patch("hope_payment_gateway.apps.gateway.admin.base.base_export") as mock_export,
    ):
        mock_get_obj.return_value = pi
        func(pi_admin, request, pi.pk)
        assert mock_export.called
        assert request.POST["delimiter"] == template.delimiter
        assert request.POST["columns"] == template.query


@pytest.mark.django_db
def test_export_payment_instruction_to_email(instruction_with_records):
    with patch("hope_payment_gateway.apps.gateway.processors.EmailMessage") as message_cls:
        filename = export_payment_instruction_to_email(instruction_with_records.pk, "admin@example.com")

    assert filename.startswith("payment_instruction_")
    kwargs = message_cls.call_args.kwargs
    assert kwargs["from_email"] == settings.DEFAULT_FROM_EMAIL
    assert kwargs["to"] == ["admin@example.com"]
    email_instance = message_cls.return_value
    email_instance.attach.assert_called_once()
    attach_args = email_instance.attach.call_args.args
    assert attach_args[0] == filename
    assert "REC-001" in attach_args[1]
    assert "PR-001" in attach_args[1]
    assert attach_args[2] == "text/csv"
    email_instance.send.assert_called_once()


@pytest.mark.django_db
def test_export_payment_instruction_to_email_without_template(bare_instruction):
    with pytest.raises(ValueError, match="No template found"):
        export_payment_instruction_to_email(bare_instruction.pk, "admin@example.com")


@pytest.mark.django_db
def test_process_payment_instruction_calls_execute():
    from hope_payment_gateway.apps.gateway.processors import EmailExportProcessor

    fsp = FinancialServiceProviderFactory.create(strategy=fqn(EmailExportProcessor))
    instruction = PaymentInstructionFactory.create(fsp=fsp)

    with patch.object(EmailExportProcessor, "execute") as mock_execute:
        result = process_payment_instruction(instruction.pk)

    mock_execute.assert_called_once()
    assert mock_execute.call_args.args[0].pk == instruction.pk
    assert result == str(instruction.pk)


@pytest.mark.django_db
def test_process_payment_instruction_calls_export_when_no_execute():
    class ExportOnly:
        def export(self, instruction):
            self.called = instruction

    strategy = ExportOnly()
    with patch("hope_payment_gateway.apps.gateway.actions.PaymentInstruction.objects") as mock_objects:
        mock_instruction = MagicMock()
        mock_instruction.pk = 999
        mock_instruction.fsp.strategy = strategy
        mock_objects.prefetch_related.return_value.get.return_value = mock_instruction

        result = process_payment_instruction(999)

    assert result == "999"
    assert strategy.called == mock_instruction


@pytest.mark.django_db
def test_process_payment_instruction_raises_for_unsupported_strategy():
    class Noop:
        pass

    with patch("hope_payment_gateway.apps.gateway.actions.PaymentInstruction.objects") as mock_objects:
        mock_instruction = MagicMock()
        mock_instruction.fsp.strategy = Noop()
        mock_objects.prefetch_related.return_value.get.return_value = mock_instruction

        with pytest.raises(ValueError, match="does not support processing"):
            process_payment_instruction(999)


@override_config(MONEYGRAM_VENDOR_NUMBER="67890")
@pytest.mark.django_db
def test_refund_with_apply_invalid_form_redirects(modeladmin, request_with_messages, mg_records_with_code):
    post_data = QueryDict(mutable=True)
    post_data.update(
        {
            "action": "moneygram_refund",
            "_selected_action": [str(r.id) for r in mg_records_with_code],
            "select_across": "0",
            "apply": "1",
            "reason": "",
        }
    )
    request_with_messages.POST = post_data
    request_with_messages.user = MagicMock()
    request_with_messages.user.has_perm.return_value = True
    queryset = PaymentRecord.objects.filter(id__in=[record.id for record in mg_records_with_code])

    with patch("hope_payment_gateway.apps.gateway.actions.moneygram_update"):
        with patch("hope_payment_gateway.apps.gateway.actions.MoneyGramClient") as mock_client:
            with patch("hope_payment_gateway.apps.gateway.actions.RefundForm") as mock_form:
                mock_form.return_value.is_valid.return_value = False
                response = moneygram_refund(modeladmin, request_with_messages, queryset)

    mock_client.return_value.refund.assert_not_called()
    assert response.status_code == 302
    assert response.url == reverse("admin:gateway_paymentrecord_changelist")
