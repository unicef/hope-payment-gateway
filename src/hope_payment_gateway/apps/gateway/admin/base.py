from __future__ import annotations

import csv
import logging
from typing import TYPE_CHECKING

from admin_extra_buttons.decorators import button, link, view
from admin_extra_buttons.mixins import ExtraButtonsMixin
from adminactions.export import base_export
from adminfilters.autocomplete import AutoCompleteFilter
from adminfilters.mixin import AdminFiltersMixin
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.options import TabularInline
from django.db.utils import IntegrityError
from django.forms import FileField, FileInput, Form

from django.http import JsonResponse
from django.shortcuts import redirect
from django.template import Context, Template
from django.template.response import TemplateResponse
from django.urls import reverse
from django_celery_boost.admin import CeleryTaskModelAdmin

from hope_payment_gateway.apps.fsp.utils import extrapolate_errors
from hope_payment_gateway.apps.gateway.actions import (
    TemplateExportForm,
    cancel_payment_records,
    export_as_template,
    export_as_template_impl,
    moneygram_refund,
    moneygram_update_status,
    western_union_update_status_action,
)
from hope_payment_gateway.apps.gateway.export import split_template_query
from hope_payment_gateway.apps.gateway.forms import (
    ExportTemplateAdminForm,
    ExportTemplateBuilderForm,
    collect_available_fields,
)
from hope_payment_gateway.apps.gateway.admin.moneygram import MoneyGramAdminMixin
from hope_payment_gateway.apps.gateway.admin.palpay import PalPayAdminMixin
from hope_payment_gateway.apps.gateway.admin.western_union import WesternUnionAdminMixin
from hope_payment_gateway.apps.gateway.models import (
    AccountType,
    AsyncJob,
    Country,
    DeliveryMechanism,
    ExportTemplate,
    FinancialServiceProvider,
    FinancialServiceProviderConfig,
    Office,
    PaymentInstruction,
    PaymentInstructionState,
    PaymentRecord,
)

if TYPE_CHECKING:
    from admin_extra_buttons.buttons import StandardButton  # pragma: no-cover
    from django.db.models import QuerySet
    from django.http import HttpResponsePermanentRedirect, HttpRequest, HttpResponseRedirect  # pragma: no-cover

logger = logging.getLogger(__name__)


class ImportCSVForm(Form):
    file = FileField(widget=FileInput(attrs={"accept": "text/csv"}))


@admin.register(PaymentRecord)
class PaymentRecordAdmin(
    PalPayAdminMixin,
    MoneyGramAdminMixin,
    WesternUnionAdminMixin,
    ExtraButtonsMixin,
    AdminFiltersMixin,
    admin.ModelAdmin,
):
    list_display = (
        "record_code",
        "fsp",
        "parent",
        "status",
        "message",
        "success",
        "remote_id",
        "payout_amount",
        "payout_date",
        "fsp_code",
        "auth_code",
        "created",
        "modified",
    )
    list_filter = (
        "status",
        "success",
        ("parent__fsp", AutoCompleteFilter),
        ("parent", AutoCompleteFilter),
        ("parent__office", AutoCompleteFilter),
    )
    search_fields = ("remote_id", "record_code", "fsp_code", "auth_code", "message")
    readonly_fields = ("fsp_data", "extra_data", "payout_date", "payout_amount")
    raw_id_fields = ("parent",)

    actions = [
        export_as_template,
        moneygram_update_status,
        moneygram_refund,
        western_union_update_status_action,
        cancel_payment_records,
    ]

    def get_queryset(self, request: "HttpRequest") -> QuerySet:
        return super().get_queryset(request).select_related("parent__fsp")

    def fsp(self, obj: PaymentRecord) -> str:
        return obj.parent.fsp.name

    def handle_error(self, resp) -> tuple:
        data = resp.data
        loglevel = messages.WARNING if resp.status_code < 500 else messages.ERROR
        msgs = extrapolate_errors(data)
        return loglevel, msgs

    @view(
        html_attrs={"style": "background-color:#88FF88;color:black"},
        label="Config",
    )
    def configuration(self, request: "HttpRequest", pk: int) -> "HttpResponseRedirect":
        obj = self.get_object(request, pk)
        config = obj.parent.configuration
        if not config:
            self.message_user(request, "No configuration found", messages.ERROR)
            return redirect("admin:gateway_paymentrecord_change", object_id=pk)
        return redirect(reverse("admin:gateway_financialserviceproviderconfig_change", args=[config.pk]))


def _can_process_instruction(obj: PaymentInstruction | None) -> bool:
    if not obj or obj.status != PaymentInstructionState.READY:
        return False
    strategy = obj.fsp.strategy
    return callable(getattr(strategy, "process", None))


@admin.register(PaymentInstruction)
class PaymentInstructionAdmin(ExtraButtonsMixin, admin.ModelAdmin):
    list_display = (
        "external_code",
        "remote_id",
        "fsp",
        "delivery_mechanism",
        "office",
        "country",
        "status",
        "active",
        "tag",
    )
    list_filter = ("fsp", "delivery_mechanism", "office", "country", "status", "active")
    search_fields = ("external_code", "remote_id", "fsp__name", "tag")
    raw_id_fields = ("fsp", "system", "office", "country")

    def get_queryset(self, request: "HttpRequest") -> QuerySet:
        return super().get_queryset(request).select_related("fsp", "delivery_mechanism", "office", "country")

    @button(label="Create template", permission="gateway.can_create_template")
    def create_template(
        self, request: "HttpRequest", pk: int
    ) -> TemplateResponse | HttpResponseRedirect | JsonResponse:
        obj = self.get_object(request, str(pk))
        if not obj:
            self.message_user(request, "Payment instruction not found", messages.ERROR)
            return redirect("admin:gateway_paymentinstruction_changelist")

        if not obj.delivery_mechanism:
            self.message_user(request, "Payment instruction has no delivery mechanism", messages.ERROR)
            return redirect("admin:gateway_paymentinstruction_change", object_id=pk)

        sample_record = obj.records.order_by("id").first()
        if not sample_record:
            self.message_user(request, "No payment records found for this instruction", messages.ERROR)
            return redirect("admin:gateway_paymentinstruction_change", object_id=pk)

        if request.method == "POST" and request.POST.get("action") == "preview":
            return self._preview_export_template(request, obj)

        available_fields = collect_available_fields(sample_record)
        existing = obj.selected_export
        initial = None
        instance = existing
        if not existing:
            initial = {
                "config_key": f"{(obj.fsp.name or 'export').lower().replace(' ', '_')}_{obj.pk}",
                "header": True,
            }

        if request.method == "POST":
            form = ExportTemplateBuilderForm(
                request.POST,
                instance=instance,
                available_fields=available_fields,
                initial=initial,
            )
            form.fields["query"].widget.attrs["data_preview_url"] = reverse(
                "admin:gateway_paymentinstruction_create_template",
                args=[pk],
            )
            if form.is_valid():
                template = form.save(commit=False)
                template.fsp = obj.fsp
                template.delivery_mechanism = obj.delivery_mechanism
                template.office = obj.office
                template.country = obj.country
                template.save()
                self.message_user(request, f"Export template saved: {template}", messages.SUCCESS)
                return redirect("admin:gateway_paymentinstruction_change", object_id=pk)
        else:
            form = ExportTemplateBuilderForm(instance=instance, available_fields=available_fields, initial=initial)
            form.fields["query"].widget.attrs["data_preview_url"] = reverse(
                "admin:gateway_paymentinstruction_create_template",
                args=[pk],
            )

        context = self.get_common_context(request, pk, title="Create export template")
        context["form"] = form
        context["original"] = obj
        context["sample_record"] = sample_record
        context["opts"] = self.model._meta
        context["has_view_permission"] = self.has_view_permission(request, obj)
        return TemplateResponse(request, "admin/gateway/export_template_builder.html", context)

    def _preview_export_template(self, request: "HttpRequest", obj: PaymentInstruction) -> JsonResponse:
        query = request.POST.get("query", "")
        headers, columns = split_template_query(query)
        pairs = [(header, column) for header, column in zip(headers, columns, strict=False) if column.strip()]
        if not pairs:
            return JsonResponse({"error": "No columns defined."}, status=400)
        headers = [header for header, _ in pairs]
        columns = [column for _, column in pairs]

        records = list(obj.records.order_by("id")[:5])
        if not records:
            return JsonResponse(
                {"headers": headers, "rows": [], "message": "No sample records found for this instruction."}
            )

        rows: list[list[str]] = []
        for record in records:
            context = Context({"obj": record})
            row: list[str] = []
            for column in columns:
                try:
                    row.append(Template(column).render(context))
                except Exception as exc:  # noqa: BLE001
                    row.append(f"<error: {exc}>")
            rows.append(row)
        return JsonResponse({"headers": headers, "rows": rows})

    @button(permission="gateway.can_export_records")
    def generate_records(self, request: "HttpRequest", pk: int) -> TemplateResponse:
        obj = self.get_object(request, str(pk))
        queryset = PaymentRecord.objects.select_related("parent__fsp").filter(parent=obj)
        export = obj.selected_export
        template = "payment_instruction/export.html"
        if not export:
            self.message_user(request, "Cannot find matching export", messages.ERROR)
            return redirect("admin:gateway_paymentinstruction_change", object_id=pk)

        # hack to use the action
        post_dict = request.POST.copy()
        post_dict["action"] = 0
        post_dict["apply"] = 1
        post_dict["_selected_action"] = []
        post_dict["select_across"] = "0"

        post_dict["delimiter"] = export.delimiter
        post_dict["quotechar"] = export.quotechar
        post_dict["quoting"] = export.quoting
        post_dict["escapechar"] = export.escapechar
        post_dict["columns"] = export.query

        request.POST = post_dict

        return base_export(
            self,
            request,
            queryset,
            name=export_as_template.short_description,
            impl=export_as_template_impl,
            title=export_as_template.short_description.capitalize(),
            action_short_description=export_as_template.short_description,
            template=template,
            form_class=TemplateExportForm,
        )

    @button(
        label="Process",
        permission="gateway.change_paymentinstruction",
        visible=lambda btn: _can_process_instruction(btn.original),
    )
    def process_instruction(self, request: "HttpRequest", pk: int) -> "HttpResponseRedirect":
        obj = self.get_object(request, str(pk))
        if not obj:
            self.message_user(request, "Payment instruction not found", messages.ERROR)
            return redirect("admin:gateway_paymentinstruction_changelist")

        if obj.status != PaymentInstructionState.READY:
            self.message_user(request, "Payment instruction must be READY to process", messages.ERROR)
            return redirect("admin:gateway_paymentinstruction_change", object_id=pk)

        strategy = obj.fsp.strategy
        if not callable(getattr(strategy, "process", None)):
            self.message_user(request, "FSP strategy does not support processing", messages.ERROR)
            return redirect("admin:gateway_paymentinstruction_change", object_id=pk)

        try:
            result = strategy.process(obj)
            if isinstance(result, AsyncJob):
                self.message_user(
                    request,
                    f"Processing scheduled (job #{result.pk}). Instruction will be updated asynchronously.",
                    messages.SUCCESS,
                )
            else:
                self.message_user(request, "Instruction processed", messages.SUCCESS)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Error processing payment instruction %s", pk)
            self.message_user(request, f"Error processing instruction: {exc}", messages.ERROR)

        return redirect("admin:gateway_paymentinstruction_change", object_id=pk)

    @button(permission="gateway.can_import_records")
    def import_records(
        self, request: "HttpRequest", pk: int
    ) -> HttpResponsePermanentRedirect | HttpResponseRedirect | TemplateResponse:
        context = self.get_common_context(request, processed=False)
        if request.method == "POST":
            form = ImportCSVForm(data=request.POST, files=request.FILES)
            if form.is_valid():
                csv_file = form.cleaned_data["file"]
                data_set = csv_file.read().decode("utf-8-sig").splitlines()
                reader = csv.DictReader(data_set)
                try:
                    instruction = self.model.objects.get(pk=pk)

                    rows = list(reader)
                    if len(rows) > settings.MAX_CSV_UPLOAD_ROWS:
                        self.message_user(
                            request,
                            f"File exceeds maximum of {settings.MAX_CSV_UPLOAD_ROWS} rows ({len(rows)} found)",
                            messages.ERROR,
                        )
                        context["form"] = form
                        return TemplateResponse(request, "admin/gateway/import_records_csv.html", context)

                    n = 0
                    for row in rows:
                        parent = self.model.objects.get(pk=pk)
                        payload = {
                            key: value
                            for key, value in row.items()
                            if key
                            in [
                                "first_name",
                                "last_name",
                                "amount",
                                "phone_no",
                                "service_provider_code",
                            ]
                        }
                        PaymentRecord.objects.create(
                            record_code=row["record_code"],
                            remote_id=row["record_code"],
                            parent=parent,
                            payload=payload,
                        )
                        n += 1

                    self.message_user(request, f"Uploaded {n} records {instruction}")

                    return redirect("admin:gateway_paymentinstruction_change", object_id=pk)
                except IntegrityError as e:
                    logger.error(e)
                    self.message_user(request, str(e), messages.ERROR)
        else:
            form = ImportCSVForm()
        context["form"] = form
        return TemplateResponse(request, "admin/gateway/import_records_csv.html", context)

    @link()
    def records(self, button: StandardButton) -> None:
        if "original" in button.context:
            obj = button.context["original"]
            url = reverse("admin:gateway_paymentrecord_changelist")
            button.href = f"{url}?parent={obj.pk}"
            button.visible = True
        else:
            button.visible = False

    @view(
        html_attrs={"style": "background-color:#88FF88;color:black"},
        label="Config",
    )
    def configuration(self, request: "HttpRequest", pk: int) -> "HttpResponseRedirect":
        obj = self.get_object(request, pk)
        config = obj.configuration
        if not config:
            self.message_user(request, "No configuration found", messages.ERROR)
            return redirect("admin:gateway_paymentinstruction_change", object_id=pk)
        return redirect(reverse("admin:gateway_financialserviceproviderconfig_change", args=[config.pk]))


class FinancialServiceProviderConfigInline(TabularInline):
    model = FinancialServiceProviderConfig
    extra = 1
    raw_id_fields = (
        "delivery_mechanism",
        "office",
        "country",
    )


@admin.register(Country)
class CountryAdmin(ExtraButtonsMixin, admin.ModelAdmin):
    list_display = ("name", "short_name", "iso_code2", "iso_code3", "iso_num")
    search_fields = ("name", "short_name", "iso_code2", "iso_code3", "iso_num")
    ordering = ("name",)


@admin.register(Office)
class OfficeAdmin(ExtraButtonsMixin, admin.ModelAdmin):
    list_display = ("name", "long_name", "slug", "code", "supervised")
    search_fields = ("name", "slug", "code")
    list_filter = ("supervised",)
    readonly_fields = ("remote_id", "slug")
    ordering = ("name",)


@admin.register(FinancialServiceProvider)
class FinancialServiceProviderAdmin(ExtraButtonsMixin, admin.ModelAdmin):
    list_display = (
        "name",
        "vendor_number",
        "remote_id",
    )
    search_fields = ("remote_id", "name", "vendor_number")
    inlines = (FinancialServiceProviderConfigInline,)


@admin.register(FinancialServiceProviderConfig)
class FinancialServiceProviderConfigAdmin(AdminFiltersMixin, ExtraButtonsMixin, admin.ModelAdmin):
    list_display = (
        "key",
        "office",
        "country",
        "label",
        "fsp",
        "delivery_mechanism",
        "required_fields",
    )
    search_fields = (
        "remote_id",
        "fsp__name",
        "country__name",
        "country__iso_code2",
        "country__iso_code3",
        "office__name",
        "office__code",
        "office__slug",
        "delivery_mechanism__name",
        "delivery_mechanism__code",
    )
    list_filter = (
        "fsp",
        "delivery_mechanism",
        ("country", AutoCompleteFilter),
        ("office", AutoCompleteFilter),
    )

    def get_queryset(self, request: "HttpRequest") -> QuerySet:
        return super().get_queryset(request).select_related("office", "country", "fsp", "delivery_mechanism")


@admin.register(AccountType)
class AccountTypeAdmin(admin.ModelAdmin):
    list_display = ("key", "label")
    search_fields = ("key", "label")


@admin.register(DeliveryMechanism)
class DeliveryMechanismAdmin(ExtraButtonsMixin, admin.ModelAdmin):
    list_display = ("code", "name", "transfer_type", "account_type")
    search_fields = ("code", "name")
    list_filter = ("transfer_type",)

    def get_queryset(self, request: "HttpRequest") -> QuerySet:
        return super().get_queryset(request).select_related("account_type")


@admin.register(ExportTemplate)
class ExportTemplateAdmin(ExtraButtonsMixin, admin.ModelAdmin):
    form = ExportTemplateAdminForm
    list_display = ("fsp", "delivery_mechanism", "office", "country", "config_key")
    search_fields = ("config_key", "delivery_mechanism__name", "fsp__name")
    raw_id_fields = ("fsp", "delivery_mechanism", "office", "country")

    def get_queryset(self, request: "HttpRequest") -> QuerySet:
        return super().get_queryset(request).select_related("fsp", "delivery_mechanism", "office", "country")


@admin.register(AsyncJob)
class AsyncJobAdmin(AdminFiltersMixin, CeleryTaskModelAdmin, admin.ModelAdmin):
    list_display = ("instruction", "type", "verbose_status", "action", "owner")
    autocomplete_fields = ("owner", "content_type")
    list_filter = (
        ("owner", AutoCompleteFilter),
        "type",
        "action",
    )

    def get_queryset(self, request: "HttpRequest") -> QuerySet:
        return super().get_queryset(request).select_related("instruction", "owner")

    def get_readonly_fields(self, request: "HttpRequest", obj: AsyncJob | None = None):
        if obj:
            return ("owner", "local_status", "type", "action", "sentry_id")
        return super().get_readonly_fields(request, obj)
