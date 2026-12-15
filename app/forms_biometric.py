from django import forms

from app.forms import _style_fields
from app.models import BiometricDevice, BiometricSettings


class BiometricSettingsForm(forms.ModelForm):
    class Meta:
        model = BiometricSettings
        fields = [
            "provider", "api_url", "api_username",
            "api_date_format", "api_timeout_seconds",
            "json_code_field", "json_time_field", "json_direction_field", "json_serial_field",
            "sync_lookback_days", "auto_build_attendance", "mark_absent_without_punch",
            "duplicate_punch_minutes", "overnight_cutoff_hours",
            "adms_enabled", "inbound_api_enabled",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style_fields(self)

    def clean(self):
        cleaned = super().clean()
        provider = cleaned.get("provider")
        if provider and provider != BiometricSettings.Provider.NONE and not cleaned.get("api_url"):
            self.add_error("api_url", "API URL is required for the selected provider.")
        url = cleaned.get("api_url") or ""
        if url and not url.lower().startswith(("http://", "https://")):
            self.add_error("api_url", "URL must start with http:// or https://")
        return cleaned


class BiometricDeviceForm(forms.ModelForm):
    class Meta:
        model = BiometricDevice
        fields = ["name", "serial_number", "location", "is_approved", "pull_via_api"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style_fields(self)
