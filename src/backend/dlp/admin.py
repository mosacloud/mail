"""Admin classes and registrations for the data loss prevention app."""

import json

from django import forms
from django.contrib import admin
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.http import HttpResponse

from .models import DlpLog, DlpSettings, SensitiveInfoType, validator_choices


@admin.register(SensitiveInfoType)
class SensitiveInfoTypeAdmin(admin.ModelAdmin):
    """Admin class for the SensitiveInfoType model"""

    fieldsets = (
        (None, {"fields": ("name", "is_active", "detection", "action")}),
        ("Pattern", {"fields": ("validators", "pattern", "hotwords", "exclusions")}),
        ("Keywords", {"fields": ("keywords",)}),
        ("AI classifier", {"fields": ("ai_description",)}),
    )
    list_display = ("name", "is_active", "detection", "action", "validators")
    list_filter = ("is_active", "detection")
    search_fields = ("name",)

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        """Pick the validators from a searchable list."""
        if db_field.name == "validators":
            return forms.MultipleChoiceField(
                label=db_field.verbose_name.capitalize(),
                choices=validator_choices,
                widget=FilteredSelectMultiple(db_field.verbose_name, False),
                required=False,
                help_text=db_field.help_text,
            )
        if db_field.name in (
            "pattern",
            "hotwords",
            "exclusions",
            "keywords",
            "ai_description",
        ):
            kwargs["widget"] = forms.Textarea(
                attrs={"rows": 3, "class": "vLargeTextField"}
            )
        return super().formfield_for_dbfield(db_field, request, **kwargs)


@admin.register(DlpSettings)
class DlpSettingsAdmin(admin.ModelAdmin):
    """Admin class for the single DlpSettings row"""

    fieldsets = (
        (
            "AI",
            {
                "fields": (
                    "ai_enabled",
                    "ai_images",
                    "ai_base_url",
                    "ai_model",
                    "ai_api_key",
                    "ai_timeout",
                    "ai_prompt",
                )
            },
        ),
        (
            "Chunks and images",
            {
                "fields": (
                    "ai_chunk_size",
                    "ai_chunk_overlap",
                    "ai_max_chunks",
                    "ai_max_images",
                )
            },
        ),
        ("Log", {"fields": ("log_enabled", "log_retention_days")}),
    )

    def has_add_permission(self, request):
        return not DlpSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        """Mask the API key."""
        if db_field.name == "ai_api_key":
            kwargs["widget"] = forms.PasswordInput(render_value=True)
        return super().formfield_for_dbfield(db_field, request, **kwargs)


@admin.register(DlpLog)
class DlpLogAdmin(admin.ModelAdmin):
    """Admin class for the DlpLog model, read-only but for the review"""

    list_display = (
        "updated_at",
        "action",
        "decision",
        "info_types",
        "ai_info_types",
        "ai_model",
        "ai_latency_ms",
        "assessment",
    )
    list_filter = ("action", "decision", "assessment", "ai_model")
    fields = (
        "updated_at",
        "message",
        "action",
        "decision",
        "info_types",
        "ai_info_types",
        "unchecked",
        "assessment",
        "notes",
        "text",
        "ai_model",
        "ai_latency_ms",
        "ai_error",
        "ai_prompt",
        "ai_response",
    )
    readonly_fields = tuple(
        name for name in fields if name not in ("assessment", "notes")
    )
    actions = ("export_jsonl",)

    def has_add_permission(self, request):
        return False

    @admin.action(description="Export selected log entries as JSONL")
    def export_jsonl(self, request, queryset):
        """Download the entries, one JSON object per line, to fine-tune on."""
        lines = [
            json.dumps(
                {
                    "updated_at": entry.updated_at.isoformat(),
                    "action": entry.action,
                    "decision": entry.decision,
                    "text": entry.text,
                    "info_types": entry.info_types,
                    "ai_info_types": entry.ai_info_types,
                    "unchecked": entry.unchecked,
                    "ai_model": entry.ai_model,
                    "ai_prompt": entry.ai_prompt,
                    "ai_response": entry.ai_response,
                    "assessment": entry.assessment,
                    "notes": entry.notes,
                },
                ensure_ascii=False,
            )
            for entry in queryset
        ]
        return HttpResponse(
            "".join(f"{line}\n" for line in lines),
            content_type="application/x-ndjson",
            headers={"Content-Disposition": 'attachment; filename="dlp-log.jsonl"'},
        )
