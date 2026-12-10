"""Admin classes and registrations for the data loss prevention app."""

from django import forms
from django.contrib import admin
from django.contrib.admin.widgets import FilteredSelectMultiple

from .models import DlpSettings, SensitiveInfoType, validator_choices


@admin.register(SensitiveInfoType)
class SensitiveInfoTypeAdmin(admin.ModelAdmin):
    """Admin class for the SensitiveInfoType model"""

    fieldsets = (
        (None, {"fields": ("name", "is_active", "detection", "action")}),
        ("Pattern", {"fields": ("validators", "pattern", "hotwords")}),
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
        if db_field.name in ("pattern", "hotwords", "keywords", "ai_description"):
            kwargs["widget"] = forms.Textarea(
                attrs={"rows": 3, "class": "vLargeTextField"}
            )
        return super().formfield_for_dbfield(db_field, request, **kwargs)


@admin.register(DlpSettings)
class DlpSettingsAdmin(admin.ModelAdmin):
    """Admin class for the single DlpSettings row"""

    fields = (
        "ai_enabled",
        "ai_base_url",
        "ai_model",
        "ai_api_key",
        "ai_timeout",
        "ai_prompt",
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
