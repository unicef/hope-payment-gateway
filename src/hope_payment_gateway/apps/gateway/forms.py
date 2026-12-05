from __future__ import annotations

import json
from typing import Any

from django import forms

from hope_payment_gateway.apps.gateway.models import ExportTemplate


class ExportBuilderWidget(forms.Textarea):
    template_name = "admin/gateway/widgets/export_builder.html"

    def __init__(self, attrs: dict[str, Any] | None = None, available_fields: list[dict[str, str]] | None = None):
        super().__init__(attrs=attrs)
        self.available_fields = available_fields or []

    def get_context(self, name: str, value: Any, attrs: dict[str, Any] | None) -> dict[str, Any]:
        context = super().get_context(name, value, attrs)
        widget_attrs = context["widget"]["attrs"]
        existing = widget_attrs.get("class", "")
        widget_attrs["class"] = f"{existing} vLargeTextField export-builder-source".strip()
        context["widget"]["available_fields_json"] = json.dumps(self.available_fields)
        context["widget"]["preview_url"] = widget_attrs.pop("data_preview_url", "")
        return context

    @property
    def media(self) -> forms.Media:
        return forms.Media(js=["gateway/admin/export_builder.js"], css={"all": ["gateway/admin/export_builder.css"]})


class ExportTemplateBuilderForm(forms.ModelForm):
    class Meta:
        model = ExportTemplate
        fields = [
            "config_key",
            "header",
            "delimiter",
            "quotechar",
            "quoting",
            "escapechar",
            "query",
        ]
        widgets = {
            "query": ExportBuilderWidget(attrs={"rows": 10, "style": "width: 100%;"}),
        }

    def __init__(self, *args: Any, available_fields: list[dict[str, str]] | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["query"].required = True
        self.fields["query"].widget = ExportBuilderWidget(
            attrs={"rows": 10, "style": "width: 100%;"},
            available_fields=available_fields or [],
        )
        self.fields["config_key"].required = True


class ExportTemplateAdminForm(forms.ModelForm):
    class Meta:
        model = ExportTemplate
        fields = [
            "fsp",
            "delivery_mechanism",
            "office",
            "country",
            "config_key",
            "query",
            "header",
            "delimiter",
            "quotechar",
            "quoting",
            "escapechar",
        ]
        widgets = {
            "query": ExportBuilderWidget(attrs={"rows": 10, "style": "width: 100%;"}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["query"].widget = ExportBuilderWidget(
            attrs={"rows": 10, "style": "width: 100%;"},
            available_fields=collect_available_fields(None),
        )


def _example_value(value: Any, max_len: int = 60) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    text = text.replace("\n", " ").strip()
    if len(text) > max_len:
        text = text[: max_len - 3] + "..."
    return text


def flatten_json_paths(data: Any, prefix: str, source: str, *, max_items: int = 200) -> list[dict[str, str]]:  # noqa: C901
    paths: list[dict[str, str]] = []

    def walk(value: Any, current: str, display: str) -> None:  # noqa: C901, PLR0911
        if len(paths) >= max_items:
            return
        if isinstance(value, dict):
            for key, nested in value.items():
                if len(paths) >= max_items:
                    return
                walk(nested, f"{current}.{key}", f"{display}.{key}")
            return
        if isinstance(value, list):
            if not value:
                paths.append({"path": current, "label": display, "source": source, "example": "[]"})
                return
            key_name = current.rsplit(".", 1)[-1]
            list_key_fields = {
                "documents": "type",
                "individuals": "relationship",
                "roles": "role",
            }
            key_field = list_key_fields.get(key_name)
            if key_field:
                for idx, item in enumerate(value):
                    if len(paths) >= max_items:
                        return
                    key_value = item.get(key_field) if isinstance(item, dict) else None
                    display_key = str(key_value).lower() if key_value else str(idx)
                    walk(item, f"{current}.{idx}", f"{display}.{display_key}")
                return
            walk(value[0], f"{current}.0", f"{display}.0")
            return
        paths.append({"path": current, "label": display, "source": source, "example": _example_value(value)})

    if isinstance(data, dict):
        for key, item in data.items():
            if len(paths) >= max_items:
                break
            walk(item, f"{prefix}.{key}", f"{prefix}.{key}")
    elif isinstance(data, list) and data:
        walk(data[0], f"{prefix}.0", f"{prefix}.0")
    return paths


def collect_available_fields(record: Any | None) -> list[dict[str, str]]:
    fields: list[dict[str, str]] = []
    base = [
        ("obj.record_code", "record_code"),
        ("obj.remote_id", "remote_id"),
        ("obj.status", "status"),
        ("obj.success", "success"),
        ("obj.message", "message"),
        ("obj.auth_code", "auth_code"),
        ("obj.fsp_code", "fsp_code"),
        ("obj.payout_amount", "payout_amount"),
        ("obj.payout_date", "payout_date"),
    ]
    for path, label in base:
        example = ""
        if record is not None:
            attr = path.rsplit(".", 1)[-1]
            example = _example_value(getattr(record, attr, None))
        fields.append({"path": path, "label": label, "source": "record", "example": example})

    if record is None:
        parent_base = [
            ("obj.parent.remote_id", "parent.remote_id"),
            ("obj.parent.external_code", "parent.external_code"),
            ("obj.parent.status", "parent.status"),
        ]
        for path, label in parent_base:
            fields.append({"path": path, "label": label, "source": "instruction", "example": ""})
        return fields

    fields.extend(flatten_json_paths(record.payload or {}, "obj.payload", "payload"))
    fields.extend(flatten_json_paths(record.extra_data or {}, "obj.extra_data", "extra_data"))

    parent = getattr(record, "parent", None)
    if parent is not None:
        for path, label in [
            ("obj.parent.remote_id", "parent.remote_id"),
            ("obj.parent.external_code", "parent.external_code"),
            ("obj.parent.status", "parent.status"),
        ]:
            attr = path.rsplit(".", 1)[-1]
            fields.append(
                {
                    "path": path,
                    "label": label,
                    "source": "instruction",
                    "example": _example_value(getattr(parent, attr, None)),
                }
            )
        fields.extend(flatten_json_paths(parent.payload or {}, "obj.parent.payload", "parent payload"))

    seen: set[str] = set()
    deduped: list[dict[str, str]] = []
    for field in fields:
        if field["path"] in seen:
            continue
        seen.add(field["path"])
        deduped.append(field)
    return deduped


def collect_available_fields_from_records(records: list[Any]) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    seen: set[str] = set()
    for record in records:
        for field in collect_available_fields(record):
            if field["path"] in seen:
                continue
            seen.add(field["path"])
            merged.append(field)
    if not merged:
        return collect_available_fields(None)
    return merged
