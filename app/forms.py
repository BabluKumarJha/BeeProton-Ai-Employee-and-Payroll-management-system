import os
from datetime import timedelta

from django import forms
from django.core.validators import FileExtensionValidator
from django.db.models import Q
from django.utils import timezone

from app.security import check_upload_content
from app.models import (
    Attendance,
    AttendanceImport,
    Employee,
    EmployeeAdvance,
    EmployeeImport,
    ExitReason,
    Holiday,
    HRPolicy,
    RehireStatus,
    LeaveRequest,
    Location,
    WorkFromHome,
    Candidate,
    JobOpening,
    RecruitmentAgency,
)


class AttendanceImportForm(forms.ModelForm):
    class Meta:
        model = AttendanceImport
        fields = ["file"]

        widgets = {
            "file": forms.ClearableFileInput(
                attrs={
                    "class": "form-control",
                    "id": "id_file",
                    "accept": ".csv,.xls,.xlsx,.dat,.txt",
                }
            )
        }

        labels = {
            "file": "Attendance file",
        }

        help_texts = {
            "file": (
                "A punch-log sheet (.csv / .xlsx / .xls: emp_id, date, time, direction) "
                "or a ZKTeco / eSSL ATTLOG file (.dat)."
            ),
        }

    def clean_file(self):
        uploaded_file = self.cleaned_data.get("file")

        if not uploaded_file:
            raise forms.ValidationError(
                "Please select an attendance file."
            )

        filename = os.path.basename(
            uploaded_file.name
        ).strip()

        extension = os.path.splitext(
            filename
        )[1].lower()

        allowed_extensions = {
            ".csv",
            ".xls",
            ".xlsx",
            ".dat",
            ".txt",
        }

        if extension not in allowed_extensions:
            raise forms.ValidationError(
                "Use a punch-log CSV / XLSX / XLS file or a ZKTeco / eSSL ATTLOG .dat file."
            )

        if uploaded_file.size == 0:
            raise forms.ValidationError(
                "The uploaded file is empty."
            )

        problem = check_upload_content(uploaded_file)
        if problem:
            raise forms.ValidationError(problem)

        # Keep only the safe base filename.
        uploaded_file.name = filename

        return uploaded_file



class EmployeeImportForm(forms.ModelForm):
    class Meta:
        model = EmployeeImport

        fields = [
            "file",
        ]

        widgets = {
            "file": forms.ClearableFileInput(
                attrs={
                    "class": "form-control",
                    "id": "id_file",
                    "accept": ".xls,.xlsx",
                }
            )
        }

        labels = {
            "file": "Upload Employee File",
        }

        help_texts = {
            "file": (
                "Supported formats: XLS, XLSX. "
                "File will be deleted after processing."
            ),
        }

    def clean_file(self):
        uploaded_file = self.cleaned_data.get("file")

        if not uploaded_file:
            raise forms.ValidationError(
                "Please select an employee file."
            )

        filename = os.path.basename(
            uploaded_file.name
        ).strip()

        extension = os.path.splitext(
            filename
        )[1].lower()

        allowed_extensions = {
            ".xls",
            ".xlsx",
        }

        if extension not in allowed_extensions:
            raise forms.ValidationError(
                "Only XLS and XLSX files are allowed."
            )

        if uploaded_file.size == 0:
            raise forms.ValidationError(
                "The uploaded file is empty."
            )

        problem = check_upload_content(uploaded_file)
        if problem:
            raise forms.ValidationError(problem)

        max_file_size = 25 * 1024 * 1024

        if uploaded_file.size > max_file_size:
            raise forms.ValidationError(
                "The file must be smaller than 25 MB."
            )

        uploaded_file.name = filename

        return uploaded_file


class EmployeeHRForm(forms.ModelForm):
    class Meta:
        model = Employee

        fields = [
            "emp_id",
            "name",
            "joining_date",
            "mobile_number",
            "emergency_contact_number",
            "designation",
            "email",
            "employment_type",
            "location",
            "shift_rule",
            "date_of_birth",
            "current_address",
            "permanent_address",
            "ctc_pm",
            "yearly_bonus",
            "is_active",
            "is_pf",
            "is_esic",
            "is_pt",
            "exit_date",
        ]

        widgets = {
            "joining_date": forms.DateInput(
                attrs={
                    "type": "date",
                    "class": "form-control",
                },
                format="%Y-%m-%d",
            ),

            "date_of_birth": forms.DateInput(
                attrs={
                    "type": "date",
                    "class": "form-control",
                },
                format="%Y-%m-%d",
            ),

            "current_address": forms.Textarea(
                attrs={
                    "rows": 3,
                    "class": "form-control",
                }
            ),

            "permanent_address": forms.Textarea(
                attrs={
                    "rows": 3,
                    "class": "form-control",
                }
            ),

            "is_active": forms.CheckboxInput(
                attrs={
                    "class": "form-check-input",
                }
            ),

            "is_pf": forms.NumberInput(
                attrs={"step": "0.01", "min": "0"}
            ),

            "is_esic": forms.NumberInput(
                attrs={"step": "0.01", "min": "0", "max": "100"}
            ),

            "is_pt": forms.NumberInput(
                attrs={"step": "0.01", "min": "0"}
            ),

            "exit_date": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
        }

    ctc_effective_from = forms.DateField(
        required=False,
        label="New CTC effective from",
        help_text=(
            "Only when changing CTC: month the new salary starts (kept in salary "
            "history for the average-salary bonus). Empty = 1st of this month."
        ),
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Active / inactive is changed only with the Disable / Enable buttons,
        # which record the reason.
        self.fields.pop("is_active", None)
        if "employment_type" in self.fields:
            self.fields["employment_type"].required = False
        if not self.instance.pk:
            self.fields.pop("ctc_effective_from", None)
        else:
            # keep it right after the CTC field
            field = self.fields.pop("ctc_effective_from")
            order = list(self.fields.items())
            index = next((i for i, (n, _) in enumerate(order) if n == "ctc_pm"), len(order) - 1) + 1
            order.insert(index, ("ctc_effective_from", field))
            self.fields = dict(order)

        for field in self.fields.values():
            if not isinstance(
                field.widget,
                forms.CheckboxInput,
            ):
                field.widget.attrs.update(
                    {
                        "class": "form-control",
                    }
                )


    def clean_employment_type(self):
        return self.cleaned_data.get("employment_type") or "ON_ROLL"

    def save(self, commit=True):
        effective = self.cleaned_data.get("ctc_effective_from")
        if effective:
            self.instance._ctc_effective_from = effective.replace(day=1)
        return super().save(commit=commit)


class EmployeeLoginAccountForm(forms.Form):
    password = forms.CharField(
        label="Password",
        min_length=6,
        required=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "placeholder": (
                    "Leave blank to keep current password"
                ),
            }
        ),
    )

    is_enabled = forms.BooleanField(
        label="Employee login enabled",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(
            attrs={
                "class": "form-check-input",
            }
        ),
    )


def _style_fields(form):
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, forms.CheckboxInput):
            widget.attrs.setdefault("class", "form-check-input")
        elif isinstance(widget, forms.Select):
            widget.attrs.setdefault("class", "form-select")
        else:
            widget.attrs.setdefault("class", "form-control")


class HRPolicyForm(forms.ModelForm):
    class Meta:
        model = HRPolicy
        exclude = ["updated_at"]
        widgets = {
            "company_address": forms.Textarea(attrs={"rows": 2}),
            "ops_middle_shift_start": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "ops_middle_shift_end": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "office_half_day_split": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style_fields(self)


class LeaveApplyForm(forms.ModelForm):
    """Used by employees in their portal."""

    class Meta:
        model = LeaveRequest
        fields = ["leave_type", "start_date", "end_date", "reason"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "reason": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, employee=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.employee = employee
        _style_fields(self)


class WorkFromHomeForm(forms.ModelForm):
    """
    Work-from-home request. HR picks the employee (head office staff only);
    in the employee portal the employee is fixed to the logged-in person.
    """

    class Meta:
        model = WorkFromHome
        fields = ["employee", "start_date", "end_date", "day_type", "reason"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "reason": forms.Textarea(attrs={"rows": 2}),
        }

    EMPLOYEE_MAX_DAYS_AHEAD = 90   # employees can plan up to ~3 months ahead
    HR_MAX_DAYS_BACK = 60          # HR can record WFH that already happened

    def __init__(self, *args, employee=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.portal = employee is not None
        if self.portal:
            # Employee portal: own request only.
            self.instance.employee = employee
            del self.fields["employee"]
        else:
            self.fields["employee"].queryset = (
                Employee.objects.filter(is_active=True, location__location_type="HO")
                .order_by("name")
            )
            self.fields["employee"].help_text = "Only active head office (office) staff are listed."
        self.fields["reason"].max_length = WorkFromHome.REASON_MAX_LENGTH
        self.fields["reason"].widget.attrs["maxlength"] = WorkFromHome.REASON_MAX_LENGTH
        _style_fields(self)

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        today = timezone.localdate()
        if start and self.portal and start < today:
            self.add_error("start_date", "Choose today or a later date.")
        if end and self.portal and end > today + timedelta(days=self.EMPLOYEE_MAX_DAYS_AHEAD):
            self.add_error(
                "end_date",
                f"You can apply up to {self.EMPLOYEE_MAX_DAYS_AHEAD} days ahead.",
            )
        if start and not self.portal and start < today - timedelta(days=self.HR_MAX_DAYS_BACK):
            self.add_error(
                "start_date",
                f"Work from home can be recorded at most {self.HR_MAX_DAYS_BACK} days back.",
            )
        return cleaned


class AttendanceEditForm(forms.ModelForm):
    """HR manual correction of one attendance day."""

    recalculate = forms.BooleanField(
        required=False,
        initial=True,
        label="Apply HR rules to these punches",
        help_text=(
            "Ticked: status/late/OT are recalculated from the IN/OUT times. "
            "Unticked: the status you choose is kept as-is."
        ),
    )

    class Meta:
        model = Attendance
        fields = ["status", "in_time", "out_time", "work_from_home", "remarks"]
        widgets = {
            "in_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "out_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style_fields(self)
        self.fields["remarks"].required = True
        self.fields["remarks"].help_text = "Reason for correction (kept for audit)."
        self.fields["work_from_home"].help_text = (
            "Main office staff only. Tick if this Present / Half Day was worked from home."
        )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("work_from_home"):
            employee = self.instance.employee
            if employee.staff_group != "HO":
                self.add_error("work_from_home", "Work from home is only for head office (office) staff.")
            elif cleaned.get("status") not in {"P", "HD"}:
                self.add_error("work_from_home", "Only a Present or Half Day can be marked as work from home.")
        return cleaned


# ---------------------------------------------------------------------
# HOLIDAY CALENDAR
# ---------------------------------------------------------------------

def _holiday_clash(holiday_date, location, exclude_pk=None):
    qs = Holiday.objects.filter(holiday_date=holiday_date)
    qs = qs.filter(location__isnull=True) if location is None else qs.filter(location=location)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.first()


class HolidayAddForm(forms.Form):
    """Add one holiday (optionally for several locations at once)."""

    holiday_date = forms.DateField(
        label="Date",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    name = forms.CharField(label="Holiday name", max_length=120)
    locations = forms.ModelMultipleChoiceField(
        label="Applies to",
        queryset=Location.objects.all(),
        required=False,
        widget=forms.SelectMultiple(attrs={"size": 6}),
        help_text="Leave empty for ALL locations. Ctrl/Cmd + click to pick several outlets.",
    )
    is_paid = forms.BooleanField(label="Paid holiday", required=False, initial=True)
    recalculate = forms.BooleanField(
        label="Update attendance already imported for this date",
        required=False,
        initial=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style_fields(self)

    def clean(self):
        data = super().clean()
        holiday_date = data.get("holiday_date")
        if not holiday_date:
            return data
        targets = list(data.get("locations") or []) or [None]
        clashes = []
        for loc in targets:
            existing = _holiday_clash(holiday_date, loc)
            if existing:
                where = loc.name if loc else "all locations"
                clashes.append(f"{where} ('{existing.name}')")
        if clashes:
            raise forms.ValidationError(
                f"A holiday already exists on {holiday_date:%d-%m-%Y} for "
                + ", ".join(clashes) + ". Edit that holiday instead."
            )
        data["targets"] = targets
        return data


class HolidayForm(forms.ModelForm):
    """Edit one holiday."""

    recalculate = forms.BooleanField(
        label="Update attendance already imported for this date",
        required=False,
        initial=True,
    )

    class Meta:
        model = Holiday
        fields = ["holiday_date", "name", "location", "is_paid"]
        labels = {
            "holiday_date": "Date",
            "name": "Holiday name",
            "location": "Applies to",
            "is_paid": "Paid holiday",
        }
        widgets = {
            "holiday_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].empty_label = "All locations"
        _style_fields(self)

    def clean(self):
        data = super().clean()
        holiday_date = data.get("holiday_date")
        if holiday_date:
            existing = _holiday_clash(holiday_date, data.get("location"), self.instance.pk)
            if existing:
                raise forms.ValidationError(
                    f"'{existing.name}' already exists on this date for "
                    f"{existing.location or 'all locations'}."
                )
        return data


class HolidayImportForm(forms.Form):
    file = forms.FileField(
        label="Holiday list file",
        validators=[FileExtensionValidator(["csv", "xlsx", "xls"])],
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,.xls,.xlsx"}),
        help_text="CSV, XLSX or XLS with columns Date, Holiday Name, Location (optional), Paid (optional).",
    )
    default_year = forms.IntegerField(
        label="Year for dates without a year",
        required=False,
        min_value=2000,
        max_value=2100,
        help_text="Only used when the file says e.g. '26 Jan' without a year.",
    )
    update_existing = forms.BooleanField(
        label="Update holidays that already exist (same date + location)",
        required=False,
        initial=True,
    )
    recalculate = forms.BooleanField(
        label="Update attendance already imported for these dates",
        required=False,
        initial=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style_fields(self)


    def clean_file(self):
        uploaded_file = self.cleaned_data.get("file")
        if uploaded_file:
            problem = check_upload_content(uploaded_file)
            if problem:
                raise forms.ValidationError(problem)
        return uploaded_file


# ---------------------------------------------------------------------
# EMPLOYEE DISABLE / ENABLE (with reason)
# ---------------------------------------------------------------------

class EmployeeDisableForm(forms.Form):
    exit_date = forms.DateField(
        label="Last working day",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Salary is not paid for days after this date.",
    )
    reason = forms.ChoiceField(
        label="Reason for leaving",
        choices=[("", "-- Select reason --")] + list(ExitReason.choices),
    )
    rehire_eligible = forms.ChoiceField(
        label="Can we rehire this person in future?",
        choices=[("", "-- Select --")] + list(RehireStatus.choices),
    )
    remarks = forms.CharField(
        label="Details / remarks",
        min_length=10,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=(
            "Write what happened (e.g. 'Joined XYZ for Rs 2,000 more, good worker' or "
            "'Cash shortage of Rs 5,000 at counter on 12-Oct, police complaint filed'). "
            "Minimum 10 characters."
        ),
    )
    confirm = forms.BooleanField(
        label="I understand the employee's portal login will be disabled.",
    )

    def __init__(self, *args, employee=None, **kwargs):
        self.employee = employee
        super().__init__(*args, **kwargs)
        _style_fields(self)

    def clean_exit_date(self):
        value = self.cleaned_data["exit_date"]
        if self.employee and self.employee.joining_date and value < self.employee.joining_date:
            raise forms.ValidationError(
                f"Cannot be before the joining date ({self.employee.joining_date:%d-%m-%Y})."
            )
        return value

    def clean_remarks(self):
        return self.cleaned_data["remarks"].strip()


class EmployeeEnableForm(forms.Form):
    class Mode:
        RESTORE = "RESTORE"
        REHIRE = "REHIRE"

    mode = forms.ChoiceField(
        label="Type",
        choices=[
            ("REHIRE", "Re-hire - employee is joining again (new joining date)"),
            ("RESTORE", "Restore - was disabled by mistake (keep original joining date)"),
        ],
        widget=forms.RadioSelect,
        initial="REHIRE",
    )
    rejoin_date = forms.DateField(
        label="Re-joining date",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Used for Re-hire. Salary starts from this date.",
    )
    remarks = forms.CharField(
        label="Reason / remarks",
        min_length=5,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Why is this employee being enabled / rehired?",
    )
    override_no_rehire = forms.BooleanField(
        required=False,
        label="I have approval to rehire even though this employee is marked 'Do NOT rehire'.",
    )

    def __init__(self, *args, employee=None, **kwargs):
        self.employee = employee
        super().__init__(*args, **kwargs)
        _style_fields(self)
        self.fields["mode"].widget.attrs["class"] = "form-check-input"

    def clean(self):
        data = super().clean()
        emp = self.employee
        if data.get("mode") == "REHIRE":
            rejoin = data.get("rejoin_date")
            if not rejoin:
                self.add_error("rejoin_date", "Enter the re-joining date.")
            else:
                from django.utils import timezone

                if rejoin > timezone.localdate():
                    self.add_error("rejoin_date", "Re-joining date cannot be in the future.")
                elif emp and emp.exit_date and rejoin <= emp.exit_date:
                    self.add_error(
                        "rejoin_date",
                        f"Must be after the last working day ({emp.exit_date:%d-%m-%Y}).",
                    )
        if (
            emp
            and emp.rehire_eligible == RehireStatus.NO
            and not data.get("override_no_rehire")
        ):
            self.add_error(
                "override_no_rehire",
                "This employee is marked 'Do NOT rehire'. Tick the box to confirm you have approval.",
            )
        return data


# ---------------------------------------------------------------------
# Locations (type + shop timings) - edited on the Policy Settings page
# ---------------------------------------------------------------------

class LocationRulesForm(forms.ModelForm):
    class Meta:
        model = Location
        fields = ["location_type", "opening_time", "closing_time"]
        widgets = {
            "location_type": forms.Select(attrs={"class": "form-select form-select-sm"}),
            **{
                name: forms.TimeInput(
                    attrs={"type": "time", "class": "form-control form-control-sm"}, format="%H:%M",
                )
                for name in ["opening_time", "closing_time"]
            },
        }


LocationRulesFormSet = forms.modelformset_factory(
    Location, form=LocationRulesForm, extra=0, can_delete=False,
)


# ---------------------------------------------------------------------
# Advances & loans
# ---------------------------------------------------------------------

class EmployeeAdvanceForm(forms.ModelForm):
    recover_from = forms.DateField(
        label="Deduct from salary month",
        widget=forms.DateInput(attrs={"type": "month"}),
        input_formats=["%Y-%m", "%Y-%m-%d"],
        help_text="First salary month to deduct from.",
    )

    class Meta:
        model = EmployeeAdvance
        fields = ["employee", "kind", "amount", "given_on", "recover_from", "installment", "remarks"]
        widgets = {
            "given_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "amount": forms.NumberInput(attrs={"step": "0.01", "min": "1"}),
            "installment": forms.NumberInput(attrs={"step": "0.01", "min": "1"}),
        }
        labels = {"installment": "Monthly deduction (Rs.)", "amount": "Amount (Rs.)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = Employee.objects.filter(is_active=True).order_by("name")
        self.fields["installment"].required = False
        self.fields["installment"].help_text = (
            "Advance: leave empty to deduct the full amount in one month. Loan: the EMI."
        )
        _style_fields(self)

    def clean(self):
        data = super().clean()
        if data.get("amount") and not data.get("installment"):
            data["installment"] = data["amount"]
            self.instance.installment = data["amount"]
        return data


# ---------------------------------------------------------------------
# Recruitment tracker
# ---------------------------------------------------------------------

class RecruitmentAgencyForm(forms.ModelForm):
    class Meta:
        model = RecruitmentAgency
        fields = ["name", "contact_person", "phone", "email", "fee_terms", "is_active", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style_fields(self)

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        clash = RecruitmentAgency.objects.filter(name__iexact=name)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("An agency with this name already exists.")
        return name


class CandidateForm(forms.ModelForm):
    # Pill-style toggles on the candidate page (Pending / Selected / Rejected).
    PILL_FIELDS = ("availability", "resume_status", "screening", "round1", "round2")

    # Short labels so nothing wraps on the form (model names stay as they are).
    LABELS = {
        "candidate_name": "Full name",
        "mobile_number": "Mobile",
        "email": "Email",
        "position": "Position",
        "opening": "Applied for (opening)",
        "agency": "By agency",
        "location": "Hiring for",
        "received_on": "Profile received",
        "expected_salary": "Expected salary",
        "availability": "Availability",
        "notice_period_days": "Notice period",
        "resume_status": "Resume",
        "screening": "Screening",
        "round1": "Round 1",
        "round2": "Round 2",
        "status": "Offer status",
        "offered_salary": "Offered salary",
        "date_of_joining": "Date of joining",
        "final_status": "Final status",
        "remarks": "Remarks",
    }

    PLACEHOLDERS = {
        "candidate_name": "e.g. Ravi Kumar",
        "mobile_number": "10-digit mobile",
        "email": "name@example.com",
        "position": "e.g. Cashier, Packer, Driver",
        "expected_salary": "0",
        "offered_salary": "0",
        "notice_period_days": "0",
        "remarks": "Interview feedback, documents pending, follow-up notes...",
    }

    class Meta:
        model = Candidate
        fields = [
            "candidate_name", "mobile_number", "email", "opening", "position", "location",
            "agency", "received_on",
            "expected_salary", "availability", "notice_period_days",
            "resume_status", "screening", "round1", "round2",
            "status", "offered_salary", "date_of_joining", "final_status",
            "remarks",
        ]
        widgets = {
            "received_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "date_of_joining": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "remarks": forms.Textarea(attrs={"rows": 3}),
            "position": forms.TextInput(attrs={"list": "position-options", "autocomplete": "off"}),
            "mobile_number": forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "off"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Active agencies only - plus the candidate's own agency if it was deactivated later.
        active = Q(is_active=True)
        if self.instance.pk and self.instance.agency_id:
            active |= Q(pk=self.instance.agency_id)
        agencies = RecruitmentAgency.objects.filter(active)
        self.fields["agency"].queryset = agencies.order_by("name")
        self.fields["agency"].empty_label = "Direct / walk-in / referral"
        self.fields["location"].queryset = Location.objects.order_by("name")
        self.fields["location"].empty_label = "Not decided yet"

        # Open / on-hold openings - plus the candidate's own opening even if it's closed now.
        live = Q(status__in=[JobOpening.Status.OPEN, JobOpening.Status.ON_HOLD])
        if self.instance.pk and self.instance.opening_id:
            live |= Q(pk=self.instance.opening_id)
        openings = JobOpening.objects.filter(live).select_related("location").order_by("title")
        self.fields["opening"].queryset = openings
        self.fields["opening"].empty_label = "Not linked to an opening"
        self.fields["opening"].label_from_instance = (
            lambda o: f"{o} ({o.get_status_display()})" if o.status != JobOpening.Status.OPEN else str(o)
        )
        self.opening_data = {
            str(o.pk): {"title": o.title, "location": o.location_id or ""} for o in openings
        }
        self.fields["position"].required = False

        for name in self.PILL_FIELDS:
            field = self.fields[name]
            field.widget = forms.RadioSelect(
                choices=field.choices, attrs={"class": "btn-check"}
            )
        for name in ("expected_salary", "offered_salary", "notice_period_days"):
            self.fields[name].widget.attrs.update({"min": "0", "step": "1", "inputmode": "numeric"})
        # Show whole rupees (12000, not 12000.00) when editing.
        for name in ("expected_salary", "offered_salary"):
            value = self.initial.get(name)
            if value is not None and value == int(value):
                self.initial[name] = int(value)
        for name, label in self.LABELS.items():
            self.fields[name].label = label
            self.fields[name].help_text = ""
        for name, text in self.PLACEHOLDERS.items():
            self.fields[name].widget.attrs.setdefault("placeholder", text)
        _style_fields(self)

    def full_clean(self):
        super().full_clean()
        # Red border on every field that has an error.
        for name in self.errors:
            if name in self.fields and name not in self.PILL_FIELDS:
                widget = self.fields[name].widget
                widget.attrs["class"] = (widget.attrs.get("class", "") + " is-invalid").strip()

    def clean_candidate_name(self):
        return " ".join(self.cleaned_data["candidate_name"].split())

    def clean_position(self):
        return " ".join((self.cleaned_data.get("position") or "").split())

    def clean(self):
        data = super().clean()
        opening = data.get("opening")
        if opening:
            if not data.get("position"):
                data["position"] = opening.title
            if not data.get("location") and opening.location_id:
                data["location"] = opening.location
        elif not data.get("position"):
            self.add_error("position", "Enter the position, or pick an opening.")
        return data



class JobOpeningForm(forms.ModelForm):
    class Meta:
        model = JobOpening
        fields = [
            "title", "location", "vacancies", "employment_type", "priority",
            "salary_min", "salary_max", "experience", "opened_on", "target_date",
            "assigned_agencies", "description", "status",
        ]
        widgets = {
            "opened_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "target_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "description": forms.Textarea(attrs={"rows": 4, "placeholder": "Duties, timing, skills, documents needed..."}),
            "title": forms.TextInput(attrs={"list": "position-options", "autocomplete": "off", "placeholder": "e.g. Cashier, Packer, Driver"}),
            "assigned_agencies": forms.CheckboxSelectMultiple,
            "experience": forms.TextInput(attrs={"placeholder": "e.g. 1-2 years, fresher OK"}),
        }
        labels = {
            "title": "Position / job profile",
            "vacancies": "Vacancies",
            "salary_min": "Budget from",
            "salary_max": "Budget up to",
            "experience": "Experience",
            "target_date": "Fill by (target)",
            "assigned_agencies": "Shared with agencies",
            "description": "Job description",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].queryset = Location.objects.order_by("name")
        self.fields["location"].empty_label = "Any / not fixed"
        self.fields["employment_type"].choices = [("", "Not decided")] + list(self.fields["employment_type"].choices)[1:]
        agencies = Q(is_active=True)
        if self.instance.pk:
            agencies |= Q(pk__in=self.instance.assigned_agencies.values("pk"))
        self.fields["assigned_agencies"].queryset = RecruitmentAgency.objects.filter(agencies).order_by("name")
        # Closing is done with the Close button (it records agency and date) - here only open / on hold.
        if not self.instance.pk or self.instance.is_active:
            self.fields["status"].choices = [
                (JobOpening.Status.OPEN, "Open"), (JobOpening.Status.ON_HOLD, "On hold"),
            ]
        else:
            self.fields.pop("status")
        for name in ("salary_min", "salary_max"):
            self.fields[name].widget.attrs.update({"min": "0", "step": "1", "placeholder": "0"})
            value = self.initial.get(name)
            if value is not None and value == int(value):
                self.initial[name] = int(value)
        self.fields["vacancies"].widget.attrs.update({"min": "1"})
        for field in self.fields.values():
            field.help_text = ""
        _style_fields(self)
        self.fields["assigned_agencies"].widget.attrs["class"] = "btn-check"

    def clean_title(self):
        return " ".join(self.cleaned_data["title"].split())

    def full_clean(self):
        super().full_clean()
        for name in self.errors:
            if name in self.fields and name != "assigned_agencies":
                widget = self.fields[name].widget
                widget.attrs["class"] = (widget.attrs.get("class", "") + " is-invalid").strip()


class CloseOpeningForm(forms.Form):
    """Close an opening: filled (by which agency / candidate, on which date) or cancelled."""

    OUTCOMES = [
        (JobOpening.Status.CLOSED, "Filled - position closed"),
        (JobOpening.Status.CANCELLED, "Cancelled - no longer needed"),
    ]
    outcome = forms.ChoiceField(choices=OUTCOMES, widget=forms.RadioSelect(attrs={"class": "btn-check"}))
    closed_on = forms.DateField(label="Closed on", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    closed_by_agency = forms.ModelChoiceField(
        queryset=RecruitmentAgency.objects.none(), required=False,
        label="Closed by agency", empty_label="Direct / walk-in / referral",
    )
    closed_by_candidate = forms.ModelChoiceField(
        queryset=Candidate.objects.none(), required=False,
        label="Hired candidate", empty_label="Not from the tracker",
    )
    close_remarks = forms.CharField(
        label="Remarks", required=False, max_length=250,
        widget=forms.TextInput(attrs={"placeholder": "e.g. Filled internally, budget cut, merged with another opening"}),
    )

    def __init__(self, *args, opening=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.opening = opening
        self.fields["closed_by_agency"].queryset = RecruitmentAgency.objects.order_by("-is_active", "name")
        self.fields["closed_by_candidate"].queryset = (
            opening.candidates.select_related("agency").order_by("candidate_name") if opening else Candidate.objects.none()
        )
        self.fields["closed_by_candidate"].label_from_instance = (
            lambda c: f"{c.candidate_name} - {c.get_final_status_display()} ({c.source_name})"
        )
        _style_fields(self)
        self.fields["outcome"].widget.attrs["class"] = "btn-check"

    def clean(self):
        data = super().clean()
        closed_on = data.get("closed_on")
        if closed_on and self.opening and self.opening.opened_on and closed_on < self.opening.opened_on:
            self.add_error("closed_on", "Closing date can't be before the opening date.")
        if closed_on and closed_on > timezone.localdate():
            self.add_error("closed_on", "Closing date can't be in the future.")
        candidate = data.get("closed_by_candidate")
        if data.get("outcome") == JobOpening.Status.CLOSED and candidate and not data.get("closed_by_agency"):
            data["closed_by_agency"] = candidate.agency  # agency of the hired candidate
        return data
