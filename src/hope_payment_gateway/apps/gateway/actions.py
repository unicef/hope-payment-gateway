from adminactions.export import base_export
from adminactions.forms import CSVConfigForm
from constance import config
from django import forms
from django.contrib import messages
from django.contrib.admin import helpers
from django.shortcuts import redirect, render
from django.utils.translation import gettext_lazy as _

from strategy_field.utils import fqn

from hope_payment_gateway.api.moneygram.client import MoneyGramClient
from hope_payment_gateway.apps.fsp.moneygram import REFUND_CHOICES
from hope_payment_gateway.apps.fsp.moneygram.tasks import moneygram_update
from hope_payment_gateway.apps.fsp.western_union.tasks import western_union_update_status
from hope_payment_gateway.apps.gateway.export import export_as_template_impl
from hope_payment_gateway.apps.gateway.models import AsyncJob, PaymentInstruction, PaymentRecordState
from hope_payment_gateway.apps.gateway.tasks import cancel_records


class ActionForm(forms.Form):
    _selected_action = forms.CharField(widget=forms.MultipleHiddenInput)
    action = forms.CharField(label="", required=True, initial="", widget=forms.HiddenInput())


class RefundForm(ActionForm):
    reason = forms.ChoiceField(choices=REFUND_CHOICES)


class TemplateExportForm(CSVConfigForm):
    _selected_action = forms.CharField(widget=forms.MultipleHiddenInput)
    select_across = forms.BooleanField(
        label="",
        required=False,
        initial=0,
        widget=forms.HiddenInput({"class": "select-across"}),
    )
    action = forms.CharField(label="", required=True, initial="", widget=forms.HiddenInput())
    header = forms.HiddenInput()
    columns = forms.CharField(
        widget=forms.Textarea,
        required=True,
        help_text="one line for each field to export",
    )

    def clean(self):
        cleaned_data = super().clean()
        cleaned_data["header"] = [value.split("#")[0] for value in self.cleaned_data["columns"].split("\r\n")]
        cleaned_data["columns"] = [value.split("#")[-1] for value in self.cleaned_data["columns"].split("\r\n")]
        return cleaned_data


def export_as_template(modeladmin, request, queryset):
    if hasattr(modeladmin, "get_template_export_form"):
        form_class = modeladmin.get_template_export_form(request, "csv") or TemplateExportForm
    else:
        form_class = TemplateExportForm
    return base_export(
        modeladmin,
        request,
        queryset,
        impl=export_as_template_impl,
        name="export_as_template",
        action_short_description=export_as_template.short_description,
        title="%s (%s)"
        % (
            export_as_template.short_description.capitalize(),
            modeladmin.opts.verbose_name_plural,
        ),
        template="payment_instruction/export.html",
        form_class=form_class,
    )


export_as_template.short_description = "Export as Template"


def export_payment_instruction_to_email(payment_instruction_id: int, send_to: str | None = None) -> str:
    """Render a Payment Instruction and email the CSV to ``send_to``.

    The email processor is always used, regardless of the template strategy.
    Used by the REST ``download``/``email_me`` endpoints (and any AsyncJob that
    carries the ``payment_instruction_id`` / ``send_to`` config) to produce the
    ``payment_instruction_{remote_id or pk}.csv`` attachment.
    """
    instruction = PaymentInstruction.objects.prefetch_related("records").get(pk=payment_instruction_id)
    template = instruction.selected_export
    if not template:
        raise ValueError("No template found")

    from hope_payment_gateway.apps.gateway.processors import EmailExportProcessor  # noqa: PLC0415

    export_file = EmailExportProcessor(instruction.fsp).export(instruction, template=template, to=send_to)
    return export_file.filename


def process_payment_instruction(payment_instruction_id: int) -> str:
    """Execute FSP processing for a payment instruction (used by AsyncJob)."""
    instruction = PaymentInstruction.objects.prefetch_related("records").get(pk=payment_instruction_id)
    strategy = instruction.fsp.strategy
    if hasattr(strategy, "execute"):
        strategy.execute(instruction)
    elif hasattr(strategy, "export"):
        strategy.export(instruction)
    else:
        raise ValueError(f"FSP strategy {type(strategy).__name__} does not support processing")
    return str(payment_instruction_id)


def moneygram_update_status(modeladmin, request, queryset):
    qs = queryset.filter(parent__fsp__vendor_number=config.MONEYGRAM_VENDOR_NUMBER)
    messages.info(request, _(f"Updating {qs.count()}"))
    moneygram_update(qs.values_list("id", flat=True))


def moneygram_refund(modeladmin, request, queryset):
    qs = queryset.filter(
        parent__fsp__vendor_number=config.MONEYGRAM_VENDOR_NUMBER,
        fsp_code__isnull=False,
    )
    moneygram_update(qs.values_list("id", flat=True))

    opts = modeladmin.model._meta
    perm = f"{opts.app_label}.can_cancel_transaction"
    if not request.user.has_perm(perm):
        messages.error(request, _("Sorry you do not have rights to execute this action"))
        return None

    initial = {
        "_selected_action": request.POST.getlist(helpers.ACTION_CHECKBOX_NAME),
        "select_across": request.POST.get("select_across") == "1",
        "action": "moneygram_refund",
    }

    if "apply" in request.POST:
        form = RefundForm(request.POST, initial=initial)
        if form.is_valid():
            reason = form.cleaned_data["reason"]
            for obj in qs:
                obj.payload.update({"refuse_reason_code": reason})
                obj.save()
                MoneyGramClient().refund(obj.fsp_code, obj.get_payload())
            messages.info(request, _(f"Updating {qs.count()}"))
        return redirect("admin:gateway_paymentrecord_changelist")

    initial.update({"_validate": 1})

    form = RefundForm(initial=initial)
    admin_form = helpers.AdminForm(form, modeladmin.get_fieldsets(request), {}, [], model_admin=modeladmin)
    ctx = {
        "title": "MoneyGram: Refund",
        "opts": opts,
        "app_label": modeladmin.model._meta.app_label,
        "form": form,
        "selection": queryset,
        "adminform": admin_form,
    }
    ctx.update(modeladmin.admin_site.each_context(request))
    return render(request, "admin/gateway/refund.html", ctx)


def western_union_update_status_action(modeladmin, request, queryset):
    if not request.user.has_perm("western_union.can_update_status"):
        messages.error(request, _("Sorry you do not have rights to execute this action"))
        return
    qs = queryset.filter(
        parent__fsp__vendor_number=config.WESTERN_UNION_VENDOR_NUMBER,
        auth_code__isnull=False,
    ).exclude(auth_code="")
    ids = list(qs.values_list("id", flat=True))
    job = AsyncJob.objects.create(
        description="Western Union update status",
        type=AsyncJob.JobType.STANDARD_TASK,
        owner=request.user,
        action=fqn(western_union_update_status),
        config={"ids": ids},
    )
    job.queue()
    messages.info(request, _(f"Scheduled Western Union status update for {len(ids)} record(s)"))


def cancel_payment_records(modeladmin, request, queryset):
    if not request.user.has_perm("gateway.can_cancel_records"):
        messages.error(request, _("Sorry you do not have rights to execute this action"))
        return
    ids = list(queryset.filter(status=PaymentRecordState.TRANSFERRED_TO_FSP).values_list("id", flat=True))
    job = AsyncJob.objects.create(
        description="Cancel payment records",
        type=AsyncJob.JobType.STANDARD_TASK,
        owner=request.user,
        action=fqn(cancel_records),
        config={"ids": ids},
    )
    job.queue()
    messages.info(request, _(f"Scheduled cancellation of {len(ids)} record(s)"))


moneygram_update_status.short_description = "MoneyGram: update status"
moneygram_refund.short_description = "MoneyGram: mass refund"
western_union_update_status_action.short_description = "Western Union: update status"
cancel_payment_records.short_description = "Cancel selected transferred to FSP records"
