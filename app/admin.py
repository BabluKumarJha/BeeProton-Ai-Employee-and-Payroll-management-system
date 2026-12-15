from django.contrib import admin
from django.db.models import Q

from app.crypto import normalize_phone, phone_index

from .models import (
    Attendance,
    BiometricDevice,
    BiometricSettings,
    PunchLog,
    PunchSyncRun,
    AttendanceImport,
    Employee,
    EmployeeImport,
    EmployeeLogin,
    EmployeeWeeklyOff,
    Holiday,
    HRPolicy,
    LeaveRequest,
    Location,
    Payroll,
    ShiftRule,
    AdvanceRecovery,
    EmployeeAdvance,
    SalaryRevision,
    ShiftAssignment,
    Candidate,
    JobOpening,
    RecruitmentAgency,
)


class SalaryRevisionInline(admin.TabularInline):
    model = SalaryRevision
    extra = 0
    fields = ("effective_from", "ctc_pm", "remarks")


class ShiftAssignmentInline(admin.TabularInline):
    model = ShiftAssignment
    extra = 0
    fields = ("shift_rule", "start_date", "end_date", "remarks")


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("emp_id", "name", "designation", "location", "employment_type", "email", "ctc_pm", "is_active", "rehire_eligible")
    list_filter = ("is_active", "employment_type", "rehire_eligible", "exit_reason", "location", "shift_rule", "designation")
    # mobile / email are encrypted: a full mobile number is matched through
    # its blind index (see get_search_results).
    search_fields = ("emp_id", "name")
    list_editable = ("employment_type", "email")
    inlines = [SalaryRevisionInline, ShiftAssignmentInline]

    def get_search_results(self, request, queryset, search_term):
        results, may_have_duplicates = super().get_search_results(request, queryset, search_term)
        index = phone_index(search_term) if len(normalize_phone(search_term)) >= 10 else ""
        if index:
            results |= queryset.filter(Q(mobile_hash=index) | Q(emergency_hash=index))
        return results, may_have_duplicates


@admin.register(SalaryRevision)
class SalaryRevisionAdmin(admin.ModelAdmin):
    list_display = ("employee", "effective_from", "ctc_pm", "remarks")
    list_filter = ("effective_from",)
    search_fields = ("employee__emp_id", "employee__name")
    raw_id_fields = ("employee",)


@admin.register(ShiftAssignment)
class ShiftAssignmentAdmin(admin.ModelAdmin):
    list_display = ("employee", "shift_rule", "start_date", "end_date", "remarks")
    list_filter = ("shift_rule", "employee__location")
    search_fields = ("employee__emp_id", "employee__name")
    autocomplete_fields = ("employee",)
    date_hierarchy = "start_date"


class AdvanceRecoveryInline(admin.TabularInline):
    model = AdvanceRecovery
    extra = 0
    fields = ("year", "month", "amount")


@admin.register(EmployeeAdvance)
class EmployeeAdvanceAdmin(admin.ModelAdmin):
    list_display = ("employee", "kind", "amount", "installment", "given_on", "recover_from", "is_active")
    list_filter = ("kind", "is_active")
    search_fields = ("employee__emp_id", "employee__name")
    raw_id_fields = ("employee",)
    inlines = [AdvanceRecoveryInline]


@admin.register(ShiftRule)
class ShiftRuleAdmin(admin.ModelAdmin):
    list_display = (
        "name", "timing", "required_hours", "grace", "used_at", "employees_count", "is_flexible", "is_active", "code",
    )
    list_display_links = ("name",)
    list_filter = ("is_active", "outlets")
    search_fields = ("name", "code", "outlets__name")
    filter_horizontal = ("outlets",)
    ordering = ("name",)
    fieldsets = (
        (None, {"fields": ("code", "name", "is_active")}),
        ("Timing", {"fields": ("shift_start", "shift_end", "required_hours", "concession_minutes", "is_flexible")}),
        ("Used at outlets / factory", {
            "fields": ("outlets",),
            "description": (
                "Branch / plant staff are checked against the linked shift whose start is nearest "
                "to their IN punch. Grace = concession minutes; late / early = Rs.100 fine (Policy Settings)."
            ),
        }),
        ("Weekly off", {"fields": ("weekly_off_is_fixed", "weekly_off_day")}),
        ("Overtime & deductions", {"classes": ("collapse",), "fields": (
            "overtime_type", "daily_overtime_after_minutes", "weekly_overtime_after_minutes",
            "overtime_rate_multiplier", "maximum_overtime_minutes_per_day", "maximum_overtime_minutes_per_week",
            "late_deduction_enabled", "early_deduction_enabled", "late_deduction_per_minute", "early_deduction_per_minute",
        )}),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("outlets", "employees")

    @admin.display(description="Timing", ordering="shift_start")
    def timing(self, obj):
        return f"{obj.shift_start:%H:%M} - {obj.shift_end:%H:%M}"

    @admin.display(description="Grace", ordering="concession_minutes")
    def grace(self, obj):
        return f"{obj.concession_minutes} min"

    @admin.display(description="Employees (own shift)")
    def employees_count(self, obj):
        return len(obj.employees.all())

    @admin.display(description="Used at outlets")
    def used_at(self, obj):
        names = [loc.name for loc in obj.outlets.all()]
        if not names:
            return "-"
        return ", ".join(names) if len(names) <= 4 else f"{', '.join(names[:4])} +{len(names) - 4} more"


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = (
        "employee", "attendance_date", "status", "in_time", "out_time",
        "work_duration", "is_late_mark", "missing_punch", "manual_override",
    )
    list_filter = ("status", "is_late_mark", "missing_punch", "manual_override", "attendance_date")
    search_fields = ("employee__emp_id", "employee__name")
    date_hierarchy = "attendance_date"
    raw_id_fields = ("employee", "source_import")

    def save_model(self, request, obj, form, change):
        # Any edit made in admin is a manual correction.
        if change:
            obj.manual_override = True
        super().save_model(request, obj, form, change)


@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    list_display = ("employee", "leave_type", "start_date", "end_date", "status", "reviewed_by")
    list_filter = ("status", "leave_type")
    search_fields = ("employee__emp_id", "employee__name")


from app.models import WFHDayLog, WorkFromHome  # noqa: E402


def _resync_wfh_range(employee, start, end):
    from app.models import Attendance
    from app.services.hr_rules import recalculate_attendance

    recalculate_attendance(
        Attendance.objects.filter(employee=employee, attendance_date__range=[start, end])
    )


@admin.register(WorkFromHome)
class WorkFromHomeAdmin(admin.ModelAdmin):
    """Fix mistakes here; saving / deleting re-checks attendance of those days."""

    list_display = ("employee", "start_date", "end_date", "day_type", "status", "source", "reviewed_by")
    list_filter = ("status", "day_type", "source")
    search_fields = ("employee__emp_id", "employee__name", "reason")
    date_hierarchy = "start_date"

    def save_model(self, request, obj, form, change):
        old = WorkFromHome.objects.filter(pk=obj.pk).first() if change else None
        super().save_model(request, obj, form, change)
        from app.services.hr_rules import sync_wfh_to_attendance

        sync_wfh_to_attendance(obj)
        if old and (old.start_date, old.end_date) != (obj.start_date, obj.end_date):
            _resync_wfh_range(old.employee, old.start_date, old.end_date)

    def delete_model(self, request, obj):
        employee, start, end = obj.employee, obj.start_date, obj.end_date
        super().delete_model(request, obj)
        _resync_wfh_range(employee, start, end)

    def delete_queryset(self, request, queryset):
        ranges = [(o.employee, o.start_date, o.end_date) for o in queryset]
        super().delete_queryset(request, queryset)
        for employee, start, end in ranges:
            _resync_wfh_range(employee, start, end)


@admin.register(WFHDayLog)
class WFHDayLogAdmin(admin.ModelAdmin):
    """HR corrections of portal login / logout; saving re-checks that day."""

    list_display = ("work_date", "employee", "login_time", "logout_time", "edited_by")
    list_filter = ("work_date",)
    search_fields = ("employee__emp_id", "employee__name", "work_summary")
    date_hierarchy = "work_date"
    readonly_fields = ("login_ip", "logout_ip", "edited_by", "created_at", "updated_at")

    def save_model(self, request, obj, form, change):
        obj.edited_by = request.user.get_username()
        super().save_model(request, obj, form, change)
        from app.services.hr_rules import sync_wfh_day

        sync_wfh_day(obj.employee, obj.work_date)

    def delete_model(self, request, obj):
        employee, day = obj.employee, obj.work_date
        super().delete_model(request, obj)
        _resync_wfh_range(employee, day, day)

    def delete_queryset(self, request, queryset):
        days = [(o.employee, o.work_date) for o in queryset]
        super().delete_queryset(request, queryset)
        for employee, day in days:
            _resync_wfh_range(employee, day, day)


@admin.register(Payroll)
class PayrollAdmin(admin.ModelAdmin):
    list_display = (
        "employee", "month", "year", "paid_days", "lop_days", "basic_salary",
        "other_earnings", "bonus_amount", "deduction_amount", "net_salary", "status",
    )
    list_filter = ("status", "year", "month")
    search_fields = ("employee__emp_id", "employee__name")


@admin.register(Holiday)
class HolidayAdmin(admin.ModelAdmin):
    list_display = ("holiday_date", "name", "location", "is_paid")
    list_filter = ("location",)


@admin.register(HRPolicy)
class HRPolicyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return not HRPolicy.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EmployeeLogin)
class EmployeeLoginAdmin(admin.ModelAdmin):
    list_display = ("employee", "username", "is_enabled")
    search_fields = ("username", "employee__name", "employee__emp_id")
    readonly_fields = ("username",)


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ("name", "location_type", "opening_time", "closing_time", "shift_rules_used")
    list_editable = ("location_type", "opening_time", "closing_time")
    list_filter = ("location_type",)
    actions = ["make_outlet_shift_rules"]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("outlet_shift_rules")

    @admin.display(description="Shift rules used")
    def shift_rules_used(self, obj):
        return ", ".join(r.name for r in obj.outlet_shift_rules.all()) or "-"

    @admin.action(description="Link Opening / Middle / Closing shift rules from opening & closing time")
    def make_outlet_shift_rules(self, request, queryset):
        from app.models import HRPolicy
        from app.services.outlet_shifts import link_automatic_rules

        policy = HRPolicy.get_solo()
        done = sum(1 for loc in queryset if link_automatic_rules(loc, policy))
        self.message_user(request, f"Shift rules linked for {done} outlet(s).")
admin.site.register(EmployeeWeeklyOff)
admin.site.register(AttendanceImport)
admin.site.register(EmployeeImport)


@admin.register(BiometricDevice)
class BiometricDeviceAdmin(admin.ModelAdmin):
    list_display = ("serial_number", "name", "location", "is_approved", "last_seen", "last_punch_at", "ip_address")
    list_filter = ("is_approved", "location")


@admin.register(PunchLog)
class PunchLogAdmin(admin.ModelAdmin):
    list_display = ("employee_code", "employee", "punch_time", "direction", "device_serial", "source")
    list_filter = ("source", "direction")
    search_fields = ("employee_code", "employee__name")
    date_hierarchy = "punch_time"
    raw_id_fields = ("employee", "device")


@admin.register(PunchSyncRun)
class PunchSyncRunAdmin(admin.ModelAdmin):
    list_display = ("started_at", "source", "ok", "fetched", "new_punches", "attendance_updated", "triggered_by")


@admin.register(BiometricSettings)
class BiometricSettingsAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return not BiometricSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


from app.models import EmployeeStatusLog  # noqa: E402


@admin.register(EmployeeStatusLog)
class EmployeeStatusLogAdmin(admin.ModelAdmin):
    list_display = ("employee", "action", "effective_date", "reason", "rehire_eligible", "created_by", "created_at")
    list_filter = ("action", "reason", "rehire_eligible")
    search_fields = ("employee__emp_id", "employee__name", "remarks")
    readonly_fields = ("created_at",)


# ---------------------------------------------------------------------
# Change history + Data backup & download - SUPERUSER ONLY
# ---------------------------------------------------------------------

from django.contrib import messages as admin_messages  # noqa: E402
from django.core.exceptions import PermissionDenied  # noqa: E402
from django.http import FileResponse, HttpResponse  # noqa: E402
from django.shortcuts import get_object_or_404, redirect  # noqa: E402
from django.urls import path  # noqa: E402
from django.utils import timezone  # noqa: E402
from django.utils.html import format_html, format_html_join  # noqa: E402

from app.models import AuditLog, DataBackup  # noqa: E402


class SuperuserOnlyAdmin(admin.ModelAdmin):
    """Hidden from and refused to everyone except superusers (HR roles included)."""

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AuditLog)
class AuditLogAdmin(SuperuserOnlyAdmin):
    """Read-only: nobody (not even a superuser) can edit or delete history here."""

    list_display = ("created_at", "username", "action_badge", "model_name", "object_repr", "changes_short", "ip_address")
    list_filter = ("action", "model_name", "username", ("created_at", admin.DateFieldListFilter))
    search_fields = ("username", "object_repr", "object_id", "note", "model_name")
    date_hierarchy = "created_at"
    list_per_page = 100
    fields = ("created_at", "username", "action", "model_name", "object_repr", "object_id", "changes_table", "note", "ip_address", "path")
    readonly_fields = fields

    def changelist_view(self, request, extra_context=None):
        extra_context = {**(extra_context or {}), "title": "Change history - who changed what"}
        return super().changelist_view(request, extra_context=extra_context)

    @admin.display(description="Action", ordering="action")
    def action_badge(self, obj):
        css = {
            "CREATE": "create", "UPDATE": "update", "DELETE": "delete",
            "LOGIN_FAILED": "delete", "BACKUP": "backup",
        }.get(obj.action, "other")
        return format_html('<b class="audit-action audit-{}">{}</b>', css, obj.get_action_display())

    @admin.display(description="Changes")
    def changes_short(self, obj):
        if not obj.changes:
            return obj.note
        items = list(obj.changes.items())
        text = "; ".join(
            f"{k}: {v[0] or '-'} → {v[1] or '-'}" if isinstance(v, list) and len(v) == 2 else f"{k}: {v}"
            for k, v in items[:4]
        )
        if len(items) > 4:
            text += f" … (+{len(items) - 4} more)"
        return text[:300]

    @admin.display(description="Changes (old → new)")
    def changes_table(self, obj):
        if not obj.changes:
            return "-"
        rows = format_html_join(
            "",
            '<tr><td class="audit-field"><b>{}</b></td>'
            '<td class="audit-old">{}</td><td>→</td>'
            '<td class="audit-new">{}</td></tr>',
            (
                (k, (v[0] if isinstance(v, list) else "") or "-", (v[1] if isinstance(v, list) else v) or "-")
                for k, v in obj.changes.items()
            ),
        )
        return format_html('<table class="audit-changes">{}</table>', rows)


@admin.register(DataBackup)
class DataBackupAdmin(SuperuserOnlyAdmin):
    change_list_template = "admin/app/databackup/change_list.html"
    list_display = ("file_name", "created_at", "kind", "created_by", "size_display", "download_link")
    list_filter = ("kind",)
    actions = ["delete_selected_backups"]

    def has_delete_permission(self, request, obj=None):
        return False  # use the action below (also removes the file)

    def changelist_view(self, request, extra_context=None):
        extra_context = {**(extra_context or {}), "title": "Data backup & download"}
        return super().changelist_view(request, extra_context=extra_context)

    def get_actions(self, request):
        if not request.user.is_superuser:
            return {}
        return super().get_actions(request)

    @admin.display(description="Download")
    def download_link(self, obj):
        return format_html('<a class="button" href="{}">Download</a>', f"{obj.pk}/download/")

    @admin.action(description="Delete selected backups (and their files)")
    def delete_selected_backups(self, request, queryset):
        from app.audit import audit_log
        from app.services.backup import backup_path

        if not request.user.is_superuser:
            raise PermissionDenied
        count = 0
        for record in queryset:
            try:
                backup_path(record).unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
            audit_log("BACKUP", record, note="Backup deleted")
            record.delete()
            count += 1
        self.message_user(request, f"{count} backup(s) deleted.")

    def get_urls(self):
        wrap = self.admin_site.admin_view
        return [
            path("create/", wrap(self.create_view), name="app_databackup_create"),
            path("excel/", wrap(self.excel_view), name="app_databackup_excel"),
            path("json/", wrap(self.json_view), name="app_databackup_json"),
            path("<int:pk>/download/", wrap(self.download_view), name="app_databackup_download"),
        ] + super().get_urls()

    def _check(self, request):
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied("Only a superuser can take or download backups.")

    def create_view(self, request):
        from app.audit import audit_log
        from app.services.backup import create_backup

        self._check(request)
        if request.method != "POST":
            return redirect("admin:app_databackup_changelist")
        try:
            record = create_backup(username=request.user.get_username(), note=request.POST.get("note", "")[:250])
        except Exception as exc:  # noqa: BLE001
            self.message_user(request, f"Backup failed: {exc}", admin_messages.ERROR)
        else:
            audit_log("BACKUP", record, note=f"Backup created ({record.size_display})")
            self.message_user(request, f"Backup {record.file_name} created ({record.size_display}).")
        return redirect("admin:app_databackup_changelist")

    def download_view(self, request, pk):
        from app.audit import audit_log
        from app.services.backup import backup_path

        self._check(request)
        record = get_object_or_404(DataBackup, pk=pk)
        file_path = backup_path(record)
        if not file_path.exists():
            self.message_user(request, "The backup file is missing from the backups folder.", admin_messages.ERROR)
            return redirect("admin:app_databackup_changelist")
        audit_log("BACKUP", record, note="Backup file downloaded")
        return FileResponse(open(file_path, "rb"), as_attachment=True, filename=record.file_name)

    def _download(self, request, data, ext, content_type, label):
        from app.audit import audit_log

        audit_log("BACKUP", None, model_label="backup", object_repr=label, note=f"{label} downloaded")
        name = f"hrm_data_{timezone.localtime():%Y-%m-%d_%H%M}.{ext}"
        response = HttpResponse(data, content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response

    def excel_view(self, request):
        from app.services.backup import export_excel

        self._check(request)
        return self._download(
            request, export_excel(), "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "All data (Excel)",
        )

    def json_view(self, request):
        from app.services.backup import export_json

        self._check(request)
        return self._download(request, export_json(), "json", "application/json", "All data (JSON)")


@admin.register(RecruitmentAgency)
class RecruitmentAgencyAdmin(admin.ModelAdmin):
    list_display = ("name", "contact_person", "phone", "email", "fee_terms", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "contact_person", "phone")


@admin.register(Candidate)
class CandidateAdmin(admin.ModelAdmin):
    list_display = (
        "candidate_name", "position", "agency", "received_on", "resume_status",
        "screening", "round1", "round2", "status", "final_status", "date_of_joining",
    )
    list_filter = ("final_status", "status", "agency", "location", "opening")
    search_fields = ("candidate_name", "position")
    date_hierarchy = "received_on"

    def get_search_results(self, request, queryset, search_term):
        results, may_have_duplicates = super().get_search_results(request, queryset, search_term)
        if len(normalize_phone(search_term)) >= 10:
            results |= queryset.filter(mobile_hash=phone_index(search_term))
        return results, may_have_duplicates
    raw_id_fields = ("employee",)
    readonly_fields = ("created_by", "created_at", "updated_at")


@admin.register(JobOpening)
class JobOpeningAdmin(admin.ModelAdmin):
    list_display = ("title", "location", "vacancies", "status", "opened_on", "closed_on", "closed_by_agency")
    list_filter = ("status", "priority", "location", "closed_by_agency")
    search_fields = ("title", "description")
    date_hierarchy = "opened_on"
    filter_horizontal = ("assigned_agencies",)
    raw_id_fields = ("closed_by_candidate",)
    readonly_fields = ("created_by", "created_at", "updated_at", "auto_closed")
