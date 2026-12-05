import json

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from hope_payment_gateway.apps.gateway.forms import (
    ExportTemplateAdminForm,
    ExportTemplateBuilderForm,
    _example_value,
    collect_available_fields,
    collect_available_fields_from_records,
    flatten_json_paths,
)
from hope_payment_gateway.apps.gateway.models import ExportTemplate
from tests.factories import (
    DeliveryMechanismFactory,
    FinancialServiceProviderFactory,
    PaymentInstructionFactory,
    PaymentRecordFactory,
)


def test_example_value_formats_scalars_and_collections():
    assert _example_value(None) == ""
    assert _example_value(True) == "True"
    assert _example_value({"a": 1}) == '{"a": 1}'
    assert _example_value(["x"]) == '["x"]'
    assert _example_value("line\nbreak") == "line break"
    assert _example_value("x" * 70).endswith("...")


def test_flatten_json_paths_handles_nested_lists_and_special_keys():
    data = {
        "name": "John",
        "roles": [{"role": "PRIMARY", "individual": {"full_name": "Hanna"}}],
        "documents": [{"type": "tax_id", "document_number": "123"}],
        "individuals": [{"relationship": "HEAD", "id": "i1"}],
        "empty": [],
        "items": [{"code": "A"}],
    }

    paths = flatten_json_paths(data, "obj.extra_data", "extra_data")
    by_path = {item["path"]: item for item in paths}

    assert by_path["obj.extra_data.name"]["example"] == "John"
    assert by_path["obj.extra_data.roles.0.role"]["label"] == "obj.extra_data.roles.primary.role"
    assert (
        by_path["obj.extra_data.documents.0.document_number"]["label"]
        == "obj.extra_data.documents.tax_id.document_number"
    )
    assert by_path["obj.extra_data.individuals.0.id"]["label"] == "obj.extra_data.individuals.head.id"
    assert by_path["obj.extra_data.empty"]["example"] == "[]"
    assert by_path["obj.extra_data.items.0.code"]["path"] == "obj.extra_data.items.0.code"


def test_flatten_json_paths_handles_top_level_list_and_max_items():
    assert flatten_json_paths([{"a": 1}], "obj.payload", "payload")[0]["path"] == "obj.payload.0.a"
    assert flatten_json_paths({"a": 1, "b": 2}, "obj.payload", "payload", max_items=1) == [
        {"path": "obj.payload.a", "label": "obj.payload.a", "source": "payload", "example": "1"}
    ]
    assert flatten_json_paths("scalar", "obj.payload", "payload") == []
    # max_items hit inside nested dict and special-key list
    nested = {"a": {"x": 1, "y": 2}}
    assert len(flatten_json_paths(nested, "obj.extra_data", "extra_data", max_items=1)) == 1
    docs = {"documents": [{"type": "tax_id", "n": "1"}, {"type": "passport", "n": "2"}]}
    assert len(flatten_json_paths(docs, "obj.extra_data", "extra_data", max_items=1)) == 1


@pytest.mark.django_db
def test_collect_available_fields_with_and_without_record():
    no_record_fields = collect_available_fields(None)
    paths = [field["path"] for field in no_record_fields]
    assert "obj.record_code" in paths
    assert "obj.parent.remote_id" in paths
    assert "obj.parent.payload" not in paths

    record = PaymentRecordFactory.create(
        payload={"amount": 10},
        extra_data={"roles": [{"role": "PRIMARY", "individual": {"full_name": "Hanna"}}]},
    )
    record.parent.payload = {"destination_country": "UA"}
    record.parent.save()

    fields = collect_available_fields(record)
    by_path = {field["path"]: field for field in fields}
    assert by_path["obj.record_code"]["example"] == record.record_code
    assert by_path["obj.parent.remote_id"]["example"] == record.parent.remote_id
    assert "obj.payload.amount" in by_path
    assert "obj.extra_data.roles.0.individual.full_name" in by_path
    assert "obj.parent.payload.destination_country" in by_path


@pytest.mark.django_db
def test_collect_available_fields_from_records_merges_and_falls_back():
    assert collect_available_fields_from_records([])[0]["path"] == "obj.record_code"

    first = PaymentRecordFactory.create(payload={"a": 1})
    second = PaymentRecordFactory.create(payload={"b": 2})
    merged = collect_available_fields_from_records([first, second])
    paths = [field["path"] for field in merged]
    assert paths.count("obj.record_code") == 1
    assert "obj.payload.a" in paths
    assert "obj.payload.b" in paths


@pytest.mark.django_db
def test_export_template_forms_initialize_widgets():
    fsp = FinancialServiceProviderFactory.create()
    dm = DeliveryMechanismFactory.create()
    record = PaymentRecordFactory.create(parent__fsp=fsp, parent__delivery_mechanism=dm, payload={"amount": 1})

    builder_form = ExportTemplateBuilderForm(available_fields=collect_available_fields(record))
    builder_context = builder_form.fields["query"].widget.get_context("query", "a#{{ obj.a }}", {"id": "id_query"})
    assert builder_context["widget"]["preview_url"] == ""
    assert "obj.payload.amount" in builder_context["widget"]["available_fields_json"]

    admin_form = ExportTemplateAdminForm()
    admin_context = admin_form.fields["query"].widget.get_context("query", "", {"id": "id_query"})
    assert '"path": "obj.record_code"' in admin_context["widget"]["available_fields_json"]


@pytest.fixture
def admin_user(db):
    user_model = get_user_model()
    return user_model.objects.create_superuser(username="admin", email="admin@example.com", password="pass")


@pytest.fixture
def admin_client(client, admin_user):
    client.force_login(admin_user)
    return client


@pytest.fixture
def instruction_with_record():
    fsp = FinancialServiceProviderFactory.create(name="ACME")
    dm = DeliveryMechanismFactory.create(code="cash")
    instruction = PaymentInstructionFactory.create(fsp=fsp, delivery_mechanism=dm)
    PaymentRecordFactory.create(
        parent=instruction,
        record_code="REC-1",
        payload={"first_name": "John", "amount": 10},
        extra_data={"roles": [{"role": "PRIMARY", "individual": {"full_name": "Hanna"}}]},
    )
    instruction.payload = {"destination_country": "UA"}
    instruction.save()
    return instruction


@pytest.mark.django_db
def test_create_template_get_renders_builder(admin_client, instruction_with_record):
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[instruction_with_record.pk])
    response = admin_client.get(url)

    assert response.status_code == 200
    content = response.content.decode()
    assert "Create export template" in content
    assert "REC-1" in content
    assert "obj.payload.first_name" in content
    assert "obj.extra_data.roles.primary.individual.full_name" in content


@pytest.mark.django_db
def test_create_template_get_prefills_existing_template(admin_client, instruction_with_record):
    ExportTemplate.objects.create(
        fsp=instruction_with_record.fsp,
        delivery_mechanism=instruction_with_record.delivery_mechanism,
        office=instruction_with_record.office,
        country=instruction_with_record.country,
        config_key="existing",
        query="record_code#{{ obj.record_code }}",
    )
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[instruction_with_record.pk])
    response = admin_client.get(url)

    assert response.status_code == 200
    assert "existing" in response.content.decode()


@pytest.mark.django_db
def test_create_template_post_saves_template(admin_client, instruction_with_record):
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[instruction_with_record.pk])
    response = admin_client.post(
        url,
        data={
            "config_key": "acme_cash",
            "header": "on",
            "delimiter": ",",
            "quotechar": '"',
            "quoting": "1",
            "escapechar": "",
            "query": "record_code#{{ obj.record_code }}\nfirst_name#{{ obj.payload.first_name }}",
        },
    )

    assert response.status_code == 302
    template = ExportTemplate.objects.get(fsp=instruction_with_record.fsp, config_key="acme_cash")
    assert template.delivery_mechanism == instruction_with_record.delivery_mechanism
    assert template.office == instruction_with_record.office
    assert template.country == instruction_with_record.country
    assert "record_code#{{ obj.record_code }}" in template.query


@pytest.mark.django_db
def test_create_template_preview_returns_json(admin_client, instruction_with_record):
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[instruction_with_record.pk])
    response = admin_client.post(
        url,
        data={
            "action": "preview",
            "query": "record_code#{{ obj.record_code }}\nname#{{ obj.payload.first_name }}",
        },
    )

    assert response.status_code == 200
    payload = json.loads(response.content)
    assert payload["headers"] == ["record_code", "name"]
    assert payload["rows"][0] == ["REC-1", "John"]


@pytest.mark.django_db
def test_create_template_preview_errors_for_empty_columns(admin_client, instruction_with_record):
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[instruction_with_record.pk])
    response = admin_client.post(url, data={"action": "preview", "query": ""})

    assert response.status_code == 400
    assert json.loads(response.content)["error"] == "No columns defined."


@pytest.mark.django_db
def test_create_template_requires_records_and_delivery_mechanism(admin_client):
    instruction = PaymentInstructionFactory.create(delivery_mechanism=None)
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[instruction.pk])

    response = admin_client.get(url)
    assert response.status_code == 302
    assert response.url.endswith(f"/paymentinstruction/{instruction.pk}/change/")

    instruction_with_dm = PaymentInstructionFactory.create()
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[instruction_with_dm.pk])
    response = admin_client.get(url)
    assert response.status_code == 302
    assert response.url.endswith(f"/paymentinstruction/{instruction_with_dm.pk}/change/")


@pytest.mark.django_db
def test_create_template_not_found_redirects(admin_client):
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[999999])
    response = admin_client.get(url)

    assert response.status_code == 302
    assert response.url.endswith("/paymentinstruction/")


@pytest.mark.django_db
def test_preview_reports_render_error_and_no_records(admin_client):
    instruction = PaymentInstructionFactory.create()
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[instruction.pk])

    # no records
    PaymentRecordFactory.create(parent=instruction, record_code="REC-ERR")
    # preview with bad template to hit exception path
    response = admin_client.post(url, data={"action": "preview", "query": "bad#{{ obj.missing|unknown }}"})
    assert response.status_code == 200
    payload = json.loads(response.content)
    assert payload["headers"] == ["bad"]
    assert payload["rows"][0][0].startswith("<error:")

    # instruction with no records: call method directly via view behavior
    empty_instruction = PaymentInstructionFactory.create()
    url = reverse("admin:gateway_paymentinstruction_create_template", args=[empty_instruction.pk])
    response = admin_client.post(url, data={"action": "preview", "query": "x#{{ obj.record_code }}"})
    # no sample record means redirect from view before preview
    assert response.status_code == 302


@pytest.mark.django_db
def test_preview_no_records_branch_direct_call(rf, admin_user):
    from django.contrib.admin.sites import AdminSite

    from hope_payment_gateway.apps.gateway.admin.base import PaymentInstructionAdmin
    from hope_payment_gateway.apps.gateway.models import PaymentInstruction

    instruction = PaymentInstructionFactory.create()
    request = rf.post("/admin/", data={"query": "x#{{ obj.record_code }}"})
    request.user = admin_user
    admin_obj = PaymentInstructionAdmin(PaymentInstruction, AdminSite())
    response = admin_obj._preview_export_template(request, instruction)

    assert response.status_code == 200
    payload = json.loads(response.content)
    assert payload["rows"] == []
    assert "No sample records" in payload["message"]
