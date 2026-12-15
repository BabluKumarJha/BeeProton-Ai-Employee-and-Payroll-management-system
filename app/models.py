from datetime import date, time, timedelta
import calendar
from decimal import Decimal

from dateutil.relativedelta import relativedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from app.crypto import phone_index
from app.fields import (
    EncryptedCharField,
    EncryptedDateField,
    EncryptedEmailField,
    EncryptedTextField,
)
from app.storage import encrypted_upload_storage


class Location(models.Model):
    class LocationType(models.TextChoices):
        NOT_SET = "", "Not set (general HR rules)"
        HEAD_OFFICE = "HO", "Main office"
        OUTLET = "OUTLET", "Branch / store (shift staff)"
        FACTORY = "FACTORY", "Plant / site (24-hour shifts)"

    name = models.CharField(
        max_length=100,
        unique=True,
    )

    location_type = models.CharField(
        max_length=10,
        choices=LocationType.choices,
        blank=True,
        default="",
        help_text=(
            "Main office: fixed Sunday off + company holidays, late marks -> half day. "
            "Outlet / Factory: rotational offs earned by days worked, no holidays, "
            "overtime on monthly hours, Rs. late fine."
        ),
    )

    opening_time = models.TimeField(
        null=True,
        blank=True,
        help_text=(
            "Outlet: opening time (Opening shift = opening time + shift hours). "
            "Main office: office start time (late = after start + grace)."
        ),
    )

    closing_time = models.TimeField(
        null=True,
        blank=True,
        help_text="Outlet: closing time. Main office: office end time.",
    )

    @property
    def is_operations(self):
        """Outlet or factory staff (rotational offs, monthly-hours overtime)."""
        return self.location_type in {
            self.LocationType.OUTLET,
            self.LocationType.FACTORY,
        }

    @property
    def is_head_office(self):
        return self.location_type == self.LocationType.HEAD_OFFICE

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ShiftRule(models.Model):
    class OvertimeType(models.TextChoices):
        NONE = "NONE", "No Overtime"
        DAILY = "DAILY", "Daily Overtime"
        WEEKLY = "WEEKLY", "Weekly Overtime"
        BOTH = "BOTH", "Daily and Weekly Overtime"

    code = models.CharField(
        max_length=30,
        unique=True,
    )

    name = models.CharField(
        max_length=100,
    )

    shift_start = models.TimeField()
    shift_end = models.TimeField()

    required_hours = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=8,
        help_text="Normal working hours per day.",
    )

    concession_minutes = models.PositiveIntegerField(
        default=0,
        help_text="Allowed late minutes without deduction.",
    )

    weekly_off_day = models.PositiveSmallIntegerField(
        default=6,
        help_text=(
            "Monday=0, Tuesday=1, Wednesday=2, Thursday=3, "
            "Friday=4, Saturday=5, Sunday=6."
        ),
    )

    weekly_off_is_fixed = models.BooleanField(
        default=True,
        help_text=(
            "If enabled, the selected weekday is weekly off. "
            "If disabled, use EmployeeWeeklyOff."
        ),
    )

    overtime_type = models.CharField(
        max_length=10,
        choices=OvertimeType.choices,
        default=OvertimeType.NONE,
    )

    daily_overtime_after_minutes = models.PositiveIntegerField(
        default=0,
        help_text=(
            "OT starts after required hours plus these extra minutes."
        ),
    )

    weekly_overtime_after_minutes = models.PositiveIntegerField(
        default=2400,
        help_text="2400 minutes equals 40 hours.",
    )

    overtime_rate_multiplier = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=1.5,
    )

    maximum_overtime_minutes_per_day = models.PositiveIntegerField(
        default=0,
        help_text="0 means no daily limit.",
    )

    maximum_overtime_minutes_per_week = models.PositiveIntegerField(
        default=0,
        help_text="0 means no weekly limit.",
    )

    late_deduction_enabled = models.BooleanField(
        default=True,
    )

    early_deduction_enabled = models.BooleanField(
        default=True,
    )

    late_deduction_per_minute = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
    )

    early_deduction_per_minute = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
    )

    is_flexible = models.BooleanField(
        default=False,
        help_text=(
            "Flexible shift: shift start/end is only a window. Late-coming "
            "and early-leaving are NOT measured; only worked hours count."
        ),
    )

    outlets = models.ManyToManyField(
        Location,
        blank=True,
        related_name="outlet_shift_rules",
        limit_choices_to={"location_type__in": ["OUTLET", "FACTORY"]},
        verbose_name="Used at outlets / factory",
        help_text=(
            "Branch / plant shifts: staff of these locations are checked against this shift "
            "(the shift whose start is nearest to their IN punch). Grace = concession minutes."
        ),
    )

    is_active = models.BooleanField(
        default=True,
    )

    class Meta:
        ordering = ["name"]

        constraints = [
            models.CheckConstraint(
                condition=Q(
                    weekly_off_day__gte=0,
                    weekly_off_day__lte=6,
                ),
                name="valid_weekly_off_day",
            ),
            models.CheckConstraint(
                condition=Q(required_hours__gt=0),
                name="required_hours_positive",
            ),
            models.CheckConstraint(
                condition=Q(overtime_rate_multiplier__gte=0),
                name="overtime_rate_not_negative",
            ),
            models.CheckConstraint(
                condition=Q(late_deduction_per_minute__gte=0),
                name="late_deduction_not_negative",
            ),
            models.CheckConstraint(
                condition=Q(early_deduction_per_minute__gte=0),
                name="early_deduction_not_negative",
            ),
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        errors = {}

        if self.shift_start and self.shift_end:
            if self.shift_start == self.shift_end:
                errors["shift_end"] = (
                    "Shift start and shift end cannot be identical."
                )

        if self.required_hours is not None:
            if self.required_hours <= 0:
                errors["required_hours"] = (
                    "Required hours must be greater than zero."
                )

        if self.weekly_off_day is not None:
            if not 0 <= self.weekly_off_day <= 6:
                errors["weekly_off_day"] = (
                    "Weekly off day must be between 0 and 6."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Automatic outlet rules ("Opening 08:00-18:00"): keep the name in step
        # with the times when HR edits them.
        import re

        match = re.fullmatch(r"(Opening|Middle|Closing) \d\d:\d\d-\d\d:\d\d", self.name or "")
        if match and (self.code or "").startswith("OUT-") and self.shift_start and self.shift_end:
            self.name = f"{match.group(1)} {self.shift_start:%H:%M}-{self.shift_end:%H:%M}"
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def outlet_names(self):
        return ", ".join(loc.name for loc in self.outlets.all())

    @property
    def weekly_off_name(self):
        days = [
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday",
            "Sunday",
        ]

        if self.weekly_off_day not in range(7):
            return "Unknown"

        return days[self.weekly_off_day]


class ExitReason(models.TextChoices):
    RESIGNED_BETTER_OFFER = "RESIGNED_BETTER_OFFER", "Resigned - better offer / higher salary"
    RESIGNED_PERSONAL = "RESIGNED_PERSONAL", "Resigned - personal / family / relocation"
    RESIGNED_HEALTH = "RESIGNED_HEALTH", "Resigned - health reasons"
    HIGHER_STUDIES = "HIGHER_STUDIES", "Left for higher studies"
    CONTRACT_END = "CONTRACT_END", "Contract / seasonal work ended"
    RETIRED = "RETIRED", "Retired"
    ABSCONDING = "ABSCONDING", "Absconding - stopped coming without notice"
    TERMINATED_THEFT = "TERMINATED_THEFT", "Terminated - theft / cash shortage / fraud"
    TERMINATED_MISCONDUCT = "TERMINATED_MISCONDUCT", "Terminated - misconduct / behaviour"
    TERMINATED_PERFORMANCE = "TERMINATED_PERFORMANCE", "Terminated - poor performance / attendance"
    DECEASED = "DECEASED", "Deceased"
    OTHER = "OTHER", "Other"


class RehireStatus(models.TextChoices):
    YES = "YES", "Eligible for rehire"
    REVIEW = "REVIEW", "Rehire only after review"
    NO = "NO", "Do NOT rehire"


# Suggested rehire status per exit reason (HR can change it).
EXIT_REASON_DEFAULT_REHIRE = {
    ExitReason.TERMINATED_THEFT: RehireStatus.NO,
    ExitReason.TERMINATED_MISCONDUCT: RehireStatus.NO,
    ExitReason.ABSCONDING: RehireStatus.REVIEW,
    ExitReason.TERMINATED_PERFORMANCE: RehireStatus.REVIEW,
    ExitReason.DECEASED: RehireStatus.NO,
}


class EmploymentType(models.TextChoices):
    ON_ROLL = "ON_ROLL", "Payroll staff"
    OFF_ROLL = "OFF_ROLL", "Contract staff"


class Employee(models.Model):
    emp_id = models.CharField(
        max_length=20,
        unique=True,
        db_index=True,
    )

    name = models.CharField(
        max_length=150,
    )

    joining_date = models.DateField()

    # Personal data below is encrypted in the database (app/fields.py).
    mobile_number = EncryptedCharField(
        max_length=15,
    )

    emergency_contact_number = EncryptedCharField(
        max_length=15,
        blank=True,
        null=True,
    )

    # Blind indexes (keyed hashes) so mobile numbers can still be searched.
    mobile_hash = models.CharField(max_length=64, blank=True, db_index=True, editable=False)
    emergency_hash = models.CharField(max_length=64, blank=True, db_index=True, editable=False)

    ctc_pm = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        verbose_name="CTC per month",
    )

    designation = models.CharField(
        max_length=120,
    )

    email = EncryptedEmailField(
        blank=True,
        help_text="Payslips are emailed here.",
    )

    employment_type = models.CharField(
        max_length=10,
        choices=EmploymentType.choices,
        default=EmploymentType.ON_ROLL,
        help_text=(
            "Payroll staff: payslip from the organisation email with organisation details. "
            "Contract staff: plain slip from the second (contract) email."
        ),
    )

    location = models.ForeignKey(
        Location,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="employees",
    )

    shift_rule = models.ForeignKey(
        ShiftRule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="employees",
    )

    date_of_birth = EncryptedDateField(
        blank=True,
        null=True,
    )

    current_address = EncryptedTextField(
        blank=True,
        null=True,
    )

    permanent_address = EncryptedTextField(
        blank=True,
        null=True,
    )

    yearly_bonus = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text=(
            "Optional manual bonus. Leave as zero for automatic bonus."
        ),
    )

    is_pf = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        verbose_name="PF amount (monthly)",
        help_text="Fixed monthly employee PF deduction in Rs. 0 = PF not applicable.",
    )

    is_esic = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        verbose_name="ESIC %",
        help_text=(
            "Employee ESIC rate in % of earned gross (e.g. 0.75). "
            "0 = ESIC not applicable."
        ),
    )

    is_pt = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        verbose_name="PT amount (monthly)",
        help_text=(
            "Monthly Professional Tax in Rs. (e.g. 200). In February the "
            "HR Policy February PT amount is used instead. 0 = PT not applicable."
        ),
    )

    exit_date = models.DateField(
        blank=True,
        null=True,
        help_text="Last working day. Salary is not paid for days after this date.",
    )

    is_active = models.BooleanField(
        default=True,
    )

    # Filled when the employee is disabled (see EmployeeStatusLog for history).
    exit_reason = models.CharField(
        max_length=30,
        choices=ExitReason.choices,
        blank=True,
    )

    exit_remarks = EncryptedTextField(
        blank=True,
        help_text="What happened - kept for future rehire decisions.",
    )

    rehire_eligible = models.CharField(
        max_length=10,
        choices=RehireStatus.choices,
        blank=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = ["emp_id"]

        indexes = [
            models.Index(fields=["name"]),
            models.Index(fields=["joining_date"]),
            models.Index(fields=["is_active"]),
            models.Index(fields=["location", "is_active"], name="emp_location_active"),
            models.Index(fields=["employment_type", "is_active"], name="emp_type_active"),
            models.Index(fields=["designation"], name="emp_designation"),
            models.Index(fields=["exit_date"], name="emp_exit_date"),
        ]

        constraints = [
            models.CheckConstraint(
                condition=Q(ctc_pm__gte=0),
                name="employee_ctc_not_negative",
            ),
            models.CheckConstraint(
                condition=Q(yearly_bonus__gte=0),
                name="employee_bonus_not_negative",
            ),
        ]

    def __str__(self):
        return f"{self.emp_id} - {self.name}"

    def clean(self):
        errors = {}

        if self.joining_date and self.joining_date > timezone.localdate():
            errors["joining_date"] = (
                "Joining date cannot be in the future."
            )

        if self.ctc_pm is not None and self.ctc_pm < 0:
            errors["ctc_pm"] = (
                "CTC cannot be negative."
            )

        if self.yearly_bonus is not None and self.yearly_bonus < 0:
            errors["yearly_bonus"] = (
                "Yearly bonus cannot be negative."
            )

        for field_name in ("is_pf", "is_esic", "is_pt"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                errors[field_name] = "This value cannot be negative."

        if self.is_esic is not None and self.is_esic > 100:
            errors["is_esic"] = "ESIC % cannot exceed 100."

        if (
            self.exit_date
            and self.joining_date
            and self.exit_date < self.joining_date
        ):
            errors["exit_date"] = "Exit date cannot be before joining date."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        self.mobile_hash = phone_index(self.mobile_number)
        self.emergency_hash = phone_index(self.emergency_contact_number)
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"mobile_hash", "emergency_hash"}

        old_ctc = None
        is_new = self.pk is None
        if not is_new:
            old_ctc = (
                Employee.objects.filter(pk=self.pk)
                .values_list("ctc_pm", flat=True)
                .first()
            )

        super().save(*args, **kwargs)

        # Keep a salary history (used for the average-salary bonus).
        if is_new or (old_ctc is not None and old_ctc != self.ctc_pm):
            effective = getattr(self, "_ctc_effective_from", None)
            if is_new or not self.salary_revisions.exists():
                effective = effective or self.joining_date
            else:
                effective = effective or timezone.localdate().replace(day=1)
            SalaryRevision.objects.update_or_create(
                employee=self,
                effective_from=effective,
                defaults={"ctc_pm": self.ctc_pm},
            )

    @property
    def staff_group(self):
        """'HO' (head office), 'OPS' (outlet/factory) or '' (not set)."""
        location = self.location
        if location is None:
            return ""
        if location.is_operations:
            return "OPS"
        if location.is_head_office:
            return "HO"
        return ""

    @property
    def is_off_roll(self):
        return self.employment_type == EmploymentType.OFF_ROLL

    @property
    def bonus_eligibility_date(self):
        policy = HRPolicy.get_solo()
        return self.joining_date + relativedelta(
            months=policy.bonus_eligibility_months,
        )

    @property
    def bonus_eligible(self):
        return timezone.localdate() >= self.bonus_eligibility_date

    @property
    def calculated_bonus_amount(self):
        """Automatic yearly bonus = HR Policy 'months of CTC' x CTC."""
        if not self.bonus_eligible:
            return 0

        policy = HRPolicy.get_solo()
        return self.ctc_pm * policy.bonus_months_of_ctc

    @property
    def bonus_amount(self):
        if self.yearly_bonus and self.yearly_bonus > 0:
            return self.yearly_bonus

        return self.calculated_bonus_amount

    @property
    def bonus_status(self):
        return (
            "Eligible"
            if self.bonus_eligible
            else "Not Eligible"
        )


class EmployeeStatusLog(models.Model):
    """Every disable / enable of an employee with the reason (audit trail)."""

    class Action(models.TextChoices):
        DISABLED = "DISABLED", "Disabled / left"
        ENABLED = "ENABLED", "Enabled / rehired"

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="status_logs",
    )
    action = models.CharField(max_length=10, choices=Action.choices)
    effective_date = models.DateField(
        help_text="Last working day (disable) or re-joining date (enable).",
    )
    reason = models.CharField(
        max_length=30,
        choices=ExitReason.choices,
        blank=True,
    )
    rehire_eligible = models.CharField(
        max_length=10,
        choices=RehireStatus.choices,
        blank=True,
    )
    remarks = models.TextField()
    created_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["employee", "-created_at"], name="statuslog_emp_created"),
        ]
        verbose_name = "Employee status change"
        verbose_name_plural = "Employee status changes"

    def __str__(self):
        return f"{self.employee} - {self.get_action_display()} on {self.effective_date}"


class SalaryRevision(models.Model):
    """Monthly CTC history. Bonus = average CTC of the 12 months before payout."""

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="salary_revisions",
    )
    effective_from = models.DateField(
        help_text="New salary applies from this date (use the 1st of the month).",
    )
    ctc_pm = models.DecimalField(
        max_digits=12, decimal_places=2,
        verbose_name="CTC per month",
    )
    remarks = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["employee", "effective_from"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "effective_from"],
                name="unique_salary_revision_date",
            ),
        ]

    def __str__(self):
        return f"{self.employee.emp_id} - {self.ctc_pm} from {self.effective_from}"


class ShiftAssignment(models.Model):
    """
    Roster: which shift an employee works between two dates.
    Used for factory day/night rotation, or to fix an outlet employee's
    shift instead of auto-detecting it from the IN punch.
    """

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="shift_assignments",
    )
    shift_rule = models.ForeignKey(
        ShiftRule,
        on_delete=models.CASCADE,
        related_name="assignments",
    )
    start_date = models.DateField()
    end_date = models.DateField(
        null=True, blank=True,
        help_text="Leave empty = until changed.",
    )
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["employee", "-start_date"]
        indexes = [
            models.Index(fields=["employee", "start_date"], name="shiftassign_emp_start"),
        ]

    def __str__(self):
        end = self.end_date or "onwards"
        return f"{self.employee.emp_id}: {self.shift_rule.name} {self.start_date} - {end}"

    def clean(self):
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot be before start date."})


class EmployeeAdvance(models.Model):
    """Salary advance or loan, recovered from salary in monthly instalments."""

    class Kind(models.TextChoices):
        ADVANCE = "ADVANCE", "Salary advance"
        LOAN = "LOAN", "Loan (monthly EMI)"

    employee = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="advances",
    )
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.ADVANCE)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    given_on = models.DateField()
    recover_from = models.DateField(
        help_text="First salary month to deduct from (any date in that month).",
    )
    installment = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Amount deducted every month. Advance: usually the full amount.",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Untick to stop recovery (e.g. waived).",
    )
    remarks = models.CharField(max_length=250, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-given_on", "-id"]
        indexes = [
            models.Index(fields=["employee", "is_active"], name="advance_emp_active"),
        ]
        verbose_name = "Advance / loan"
        verbose_name_plural = "Advances & loans"
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="advance_amount_positive"),
            models.CheckConstraint(condition=Q(installment__gt=0), name="advance_installment_positive"),
        ]

    def __str__(self):
        return f"{self.employee.emp_id} - {self.get_kind_display()} {self.amount}"

    def clean(self):
        errors = {}
        if self.amount is not None and self.installment is not None:
            if self.installment > self.amount:
                errors["installment"] = "Instalment cannot be more than the amount."
        if self.given_on and self.recover_from and self.recover_from.replace(day=1) < self.given_on.replace(day=1):
            errors["recover_from"] = "Recovery cannot start before the month it was given."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.recover_from:
            self.recover_from = self.recover_from.replace(day=1)
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def recovered(self):
        return self.recoveries.aggregate(t=models.Sum("amount"))["t"] or 0

    @property
    def outstanding(self):
        return max(0, self.amount - self.recovered)

    @property
    def is_cleared(self):
        return self.outstanding <= 0


class AdvanceRecovery(models.Model):
    """One month's deduction for an advance / loan (written by Generate Payroll)."""

    advance = models.ForeignKey(
        EmployeeAdvance,
        on_delete=models.CASCADE,
        related_name="recoveries",
    )
    year = models.PositiveIntegerField()
    month = models.PositiveSmallIntegerField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["year", "month"]
        constraints = [
            models.UniqueConstraint(
                fields=["advance", "year", "month"],
                name="unique_advance_recovery_month",
            ),
        ]

    def __str__(self):
        return f"{self.advance} - {self.month:02d}/{self.year}: {self.amount}"


class LeaveRequest(models.Model):
    class LeaveType(models.TextChoices):
        CASUAL = "CASUAL", "Casual Leave"
        SICK = "SICK", "Sick Leave"
        EARNED = "EARNED", "Earned Leave"
        EMERGENCY = "EMERGENCY", "Emergency Leave"
        UNPAID = "UNPAID", "Unpaid Leave"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="leave_requests",
    )

    leave_type = models.CharField(
        max_length=20,
        choices=LeaveType.choices,
        default=LeaveType.CASUAL,
    )

    start_date = models.DateField()
    end_date = models.DateField()

    reason = models.TextField()

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    applied_on = models.DateTimeField(
        auto_now_add=True,
    )

    reviewed_on = models.DateTimeField(
        blank=True,
        null=True,
    )

    reviewed_by = models.CharField(
        max_length=150,
        blank=True,
        null=True,
    )

    remarks = models.TextField(
        blank=True,
        null=True,
    )

    PAID_TYPES = {"CASUAL", "SICK", "EARNED", "EMERGENCY"}

    class Meta:
        ordering = ["-applied_on"]
        indexes = [
            models.Index(fields=["employee", "status", "start_date"], name="leave_emp_status_start"),
            models.Index(fields=["status", "start_date", "end_date"], name="leave_status_dates"),
        ]

        permissions = [
            ("approve_leave", "Can approve or reject leave requests"),
        ]

        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=F("start_date")),
                name="leave_end_after_start",
            ),
        ]

    def __str__(self):
        return (
            f"{self.employee.emp_id} - "
            f"{self.leave_type} - {self.status}"
        )

    def clean(self):
        errors = {}

        if self.start_date and self.end_date:
            if self.end_date < self.start_date:
                errors["end_date"] = (
                    "End date cannot be before start date."
                )

        if self.employee_id and self.start_date:
            if self.start_date < self.employee.joining_date:
                errors["start_date"] = (
                    "Leave cannot start before joining date."
                )

        if (
            self.employee_id
            and self.start_date
            and self.end_date
            and self.status != self.Status.REJECTED
        ):
            overlapping = (
                LeaveRequest.objects
                .filter(
                    employee_id=self.employee_id,
                    start_date__lte=self.end_date,
                    end_date__gte=self.start_date,
                )
                .exclude(status=self.Status.REJECTED)
                .exclude(pk=self.pk)
            )
            if overlapping.exists():
                errors["start_date"] = (
                    "Another pending/approved leave already covers "
                    "some of these dates."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def days(self):
        if not self.start_date or not self.end_date:
            return 0

        return (
            self.end_date - self.start_date
        ).days + 1

    @property
    def is_paid(self):
        return self.leave_type in self.PAID_TYPES


class WorkFromHome(models.Model):
    """
    Work-from-home request - head office (office) staff only.

    Approved days with no biometric punches are marked Present (full day)
    or Half Day (half day) instead of Absent, and flagged as WFH.
    Branch / plant staff cannot have WFH.
    """

    class DayType(models.TextChoices):
        FULL = "FULL", "Full day from home"
        HALF = "HALF", "Half day from home (other half in office)"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    ACTIVE_STATUSES = ("PENDING", "APPROVED")
    MAX_DAYS = 31           # one request covers at most a month
    REASON_MAX_LENGTH = 1000

    class Source(models.TextChoices):
        HR = "HR", "Added by HR (approved directly)"
        EMPLOYEE = "EMPLOYEE", "Requested by employee"

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="wfh_requests",
        # Not limit_choices_to: a rejected request must stay savable after the
        # employee moves; clean() enforces head-office-only for active requests.
        help_text="Only head office (office) staff can work from home.",
    )

    start_date = models.DateField()
    end_date = models.DateField()

    day_type = models.CharField(
        max_length=10,
        choices=DayType.choices,
        default=DayType.FULL,
        verbose_name="Full / half day",
    )

    reason = models.TextField()

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    source = models.CharField(
        max_length=10,
        choices=Source.choices,
        default=Source.EMPLOYEE,
        verbose_name="Added by",
    )

    applied_on = models.DateTimeField(auto_now_add=True)

    reviewed_on = models.DateTimeField(blank=True, null=True)

    reviewed_by = models.CharField(max_length=150, blank=True)

    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-applied_on", "-id"]
        indexes = [
            models.Index(fields=["employee", "status", "start_date"], name="wfh_emp_status_start"),
            models.Index(fields=["status", "start_date", "end_date"], name="wfh_status_dates"),
        ]
        verbose_name = "Work from home request"
        verbose_name_plural = "Work from home requests"
        permissions = [
            ("approve_wfh", "Can approve, reject or cancel work-from-home requests"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=F("start_date")),
                name="wfh_end_after_start",
            ),
        ]

    def __str__(self):
        return f"{self.employee.emp_id} - WFH {self.start_date} to {self.end_date} - {self.status}"

    def clean(self):
        errors = {}

        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors["end_date"] = "End date cannot be before start date."
        elif self.start_date and self.end_date and self.days > self.MAX_DAYS:
            errors["end_date"] = (
                f"One request can cover at most {self.MAX_DAYS} days. "
                "Add a second request for the rest."
            )

        if self.reason and len(self.reason) > self.REASON_MAX_LENGTH:
            errors["reason"] = f"Keep the reason under {self.REASON_MAX_LENGTH} characters."

        # Rejected / cancelled requests are history: they can always be saved,
        # even if the employee has since moved or left.
        if self.employee_id and self.status in self.ACTIVE_STATUSES:
            employee = self.employee
            if employee.staff_group != "HO":
                errors["employee"] = (
                    "Work from home is only for head office (office) staff. "
                    f"{employee.name} is not at a head office location."
                )
            elif not employee.is_active:
                errors["employee"] = f"{employee.name} is not an active employee."
            elif self.start_date and employee.joining_date and self.start_date < employee.joining_date:
                errors["start_date"] = "Work from home cannot start before the joining date."
            elif self.end_date and employee.exit_date and self.end_date > employee.exit_date:
                errors["end_date"] = (
                    f"{employee.name} leaves on {employee.exit_date:%d %b %Y}; "
                    "work from home cannot go past that date."
                )

        if (
            not errors
            and self.employee_id
            and self.start_date
            and self.end_date
            and self.status in self.ACTIVE_STATUSES
        ):
            overlap = (
                WorkFromHome.objects.filter(
                    employee_id=self.employee_id,
                    status__in=self.ACTIVE_STATUSES,
                    start_date__lte=self.end_date,
                    end_date__gte=self.start_date,
                )
                .exclude(pk=self.pk)
            )
            if overlap.exists():
                errors["start_date"] = (
                    "Another pending/approved work-from-home request already "
                    "covers some of these dates."
                )
            leave = (
                LeaveRequest.objects.filter(
                    employee_id=self.employee_id,
                    status__in=[LeaveRequest.Status.PENDING, LeaveRequest.Status.APPROVED],
                    start_date__lte=self.end_date,
                    end_date__gte=self.start_date,
                )
                .first()
            )
            if leave is not None:
                errors["start_date"] = (
                    f"A {leave.get_status_display().lower()} leave "
                    f"({leave.start_date:%d %b} - {leave.end_date:%d %b}) already "
                    "covers some of these dates."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def days(self):
        if not self.start_date or not self.end_date:
            return 0
        return (self.end_date - self.start_date).days + 1

    @property
    def is_full_day(self):
        return self.day_type == self.DayType.FULL


class WFHDayLog(models.Model):
    """
    One work-from-home day of an employee: Punch In / Punch Out pressed in
    the employee portal (signing in to the portal alone is NOT a punch) plus
    an optional note of what they did. Every press is also stored as a raw
    punch in PunchLog (source "Work from home"). Only counted for attendance
    when an approved WorkFromHome request covers the date.
    """

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="wfh_logs",
    )
    work_date = models.DateField(db_index=True)
    wfh_request = models.ForeignKey(
        WorkFromHome,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="day_logs",
    )
    login_time = models.TimeField(verbose_name="Punch in")
    logout_time = models.TimeField(null=True, blank=True, verbose_name="Punch out")
    work_summary = models.TextField(
        blank=True,
        verbose_name="Work done today",
        help_text="Optional - what the employee worked on.",
    )
    login_ip = models.GenericIPAddressField(null=True, blank=True, verbose_name="Punch in IP")
    logout_ip = models.GenericIPAddressField(null=True, blank=True, verbose_name="Punch out IP")
    edited_by = models.CharField(
        max_length=150,
        blank=True,
        help_text="Set when HR corrected the times.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-work_date", "employee__emp_id"]
        verbose_name = "Work from home day log"
        verbose_name_plural = "Work from home day logs"
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "work_date"],
                name="unique_employee_wfh_day",
            ),
        ]

    def __str__(self):
        return f"{self.employee.emp_id} - WFH {self.work_date}"

    SUMMARY_MAX_LENGTH = 2000

    def clean(self):
        errors = {}
        if self.login_time and self.logout_time and self.logout_time < self.login_time:
            errors["logout_time"] = "Punch out cannot be before punch in."
        if self.work_date and self.work_date > timezone.localdate():
            errors["work_date"] = "Work date cannot be in the future."
        if self.employee_id and self.employee.staff_group != "HO":
            errors["employee"] = "Work from home is only for head office (office) staff."
        if self.work_summary and len(self.work_summary) > self.SUMMARY_MAX_LENGTH:
            errors["work_summary"] = f"Keep the note under {self.SUMMARY_MAX_LENGTH} characters."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def worked_minutes(self):
        if not self.login_time or not self.logout_time:
            return 0
        return max(
            0,
            (self.logout_time.hour * 60 + self.logout_time.minute)
            - (self.login_time.hour * 60 + self.login_time.minute),
        )

    @property
    def worked_hours_text(self):
        minutes = self.worked_minutes
        return f"{minutes // 60}h {minutes % 60:02d}m" if minutes else "-"


class Payroll(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        GENERATED = "GENERATED", "Generated"
        PAID = "PAID", "Paid"

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="payrolls",
    )

    month = models.PositiveSmallIntegerField(
        help_text="Month number from 1 to 12.",
    )

    year = models.PositiveIntegerField()

    basic_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    bonus_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
    )

    deduction_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="Statutory + other deductions (PF, ESIC, PT, late penalty).",
    )

    other_earnings = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="Weekly-off / holiday work pay and overtime pay.",
    )

    monthly_ctc = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
    )
    salary_days = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text="Divisor used for the per-day rate (e.g. 30).",
    )
    paid_days = models.DecimalField(
        max_digits=6, decimal_places=2, default=0,
    )
    lop_days = models.DecimalField(
        max_digits=6, decimal_places=2, default=0,
    )
    attendance_deduction = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
    )
    extra_days = models.DecimalField(
        max_digits=6, decimal_places=2, default=0,
        help_text="Days credited for working on weekly off / holiday.",
    )
    late_marks = models.PositiveIntegerField(default=0)
    early_marks = models.PositiveIntegerField(default=0)
    pf_deduction = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
    )
    esic_deduction = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
    )
    pt_deduction = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
    )
    earned_offs = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text="Branch / plant: paid weekly offs earned by days worked.",
    )
    overtime_hours = models.DecimalField(
        max_digits=7, decimal_places=2, default=0,
    )
    overtime_pay = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
    )
    late_fine = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text="Branch / plant: Rs. per late day.",
    )
    advance_deduction = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text="Advance / loan instalments recovered this month.",
    )
    slip_emailed_at = models.DateTimeField(
        null=True, blank=True,
    )

    gross_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
    )

    net_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )

    generated_on = models.DateTimeField(
        auto_now_add=True,
    )

    paid_on = models.DateTimeField(
        blank=True,
        null=True,
    )

    notes = models.TextField(
        blank=True,
        null=True,
    )

    class Meta:
        ordering = ["-year", "-month", "-id"]
        indexes = [
            models.Index(fields=["year", "month", "status"], name="payroll_period_status"),
        ]

        permissions = [
            ("generate_payroll", "Can generate monthly payroll"),
            ("mark_payroll_paid", "Can mark payroll as paid"),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["employee", "month", "year"],
                name="unique_employee_payroll_month",
            ),
            models.CheckConstraint(
                condition=Q(month__gte=1, month__lte=12),
                name="payroll_valid_month",
            ),
            models.CheckConstraint(
                condition=Q(basic_salary__gte=0),
                name="payroll_basic_salary_not_negative",
            ),
            models.CheckConstraint(
                condition=Q(bonus_amount__gte=0),
                name="payroll_bonus_not_negative",
            ),
            models.CheckConstraint(
                condition=Q(deduction_amount__gte=0),
                name="payroll_deduction_not_negative",
            ),
        ]

    def __str__(self):
        return (
            f"{self.employee.emp_id} - "
            f"{self.month:02d}/{self.year}"
        )

    def clean(self):
        errors = {}

        if self.month is None or not 1 <= self.month <= 12:
            errors["month"] = (
                "Month must be between 1 and 12."
            )

        if self.year is None or self.year < 1:
            errors["year"] = (
                "Year must be greater than zero."
            )

        if self.basic_salary is not None:
            if self.basic_salary < 0:
                errors["basic_salary"] = (
                    "Basic salary cannot be negative."
                )

        if self.bonus_amount is not None:
            if self.bonus_amount < 0:
                errors["bonus_amount"] = (
                    "Bonus amount cannot be negative."
                )

        if self.deduction_amount is not None:
            if self.deduction_amount < 0:
                errors["deduction_amount"] = (
                    "Deduction amount cannot be negative."
                )

        if errors:
            raise ValidationError(errors)

        if not self.employee_id:
            return

        payroll_date = date(
            self.year,
            self.month,
            1,
        )

        employee_joining_month = (
            self.employee.joining_date.replace(day=1)
        )

        if payroll_date < employee_joining_month:
            raise ValidationError(
                "Payroll cannot be created before the employee joined."
            )

    def save(self, *args, **kwargs):
        self.gross_salary = (
            self.basic_salary
            + self.other_earnings
            + self.bonus_amount
        )

        self.net_salary = (
            self.gross_salary
            - self.deduction_amount
        )

        if self.net_salary < 0:
            raise ValidationError(
                "Net salary cannot be negative."
            )

        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def month_name(self):
        if not self.month or not 1 <= self.month <= 12:
            return ""

        return calendar.month_name[self.month]


class AttendanceImport(models.Model):
    class Status(models.TextChoices):
        PROCESSING = "PROCESSING", "Processing"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    file = models.FileField(
        upload_to="attendance_imports/%Y/%m/",
        storage=encrypted_upload_storage,
    )

    original_filename = models.CharField(
        max_length=255,
        blank=True,
    )

    report_month = models.PositiveSmallIntegerField(
        blank=True,
        null=True,
    )

    report_year = models.PositiveIntegerField(
        blank=True,
        null=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PROCESSING,
    )

    total_rows = models.PositiveIntegerField(
        default=0,
    )

    imported_rows = models.PositiveIntegerField(
        default=0,
    )

    skipped_rows = models.PositiveIntegerField(
        default=0,
    )

    error_message = models.TextField(
        blank=True,
        null=True,
    )

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )

    uploaded_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = ["-uploaded_at"]

        permissions = [
            ("import_attendance", "Can import biometric attendance files"),
        ]

        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(report_month__isnull=True)
                    | Q(
                        report_month__gte=1,
                        report_month__lte=12,
                    )
                ),
                name="valid_import_report_month",
            ),
            models.CheckConstraint(
                condition=(
                    Q(report_year__isnull=True)
                    | Q(report_year__gte=1900)
                ),
                name="valid_import_report_year",
            ),
            models.CheckConstraint(
                condition=Q(total_rows__gte=0),
                name="import_total_rows_positive",
            ),
            models.CheckConstraint(
                condition=Q(imported_rows__gte=0),
                name="import_imported_rows_positive",
            ),
            models.CheckConstraint(
                condition=Q(skipped_rows__gte=0),
                name="import_skipped_rows_positive",
            ),
        ]

    def __str__(self):
        return self.original_filename or self.file.name

    def clean(self):
        errors = {}

        if self.report_month is not None:
            if not 1 <= self.report_month <= 12:
                errors["report_month"] = (
                    "Report month must be between 1 and 12."
                )

        if self.report_year is not None:
            if self.report_year < 1900:
                errors["report_year"] = (
                    "Report year must be 1900 or later."
                )

        if self.imported_rows > self.total_rows:
            errors["imported_rows"] = (
                "Imported rows cannot exceed total rows."
            )

        if self.skipped_rows > self.total_rows:
            errors["skipped_rows"] = (
                "Skipped rows cannot exceed total rows."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Attendance(models.Model):
    class Status(models.TextChoices):
        PRESENT = "P", "Present"
        ABSENT = "A", "Absent"
        WEEKLY_OFF = "WO", "Weekly Off"
        HOLIDAY = "H", "Holiday"
        LEAVE = "L", "Paid Leave"
        HALF_DAY = "HD", "Half Day"
        LOP = "LOP", "Loss of Pay"
        WORKED_OFF = "WOP", "Worked on Weekly Off / Holiday"

    # Statuses on which the employee is NOT expected to work.
    NON_WORKING_STATUSES = {"WO", "H"}
    # Statuses that mean the employee actually worked.
    WORKED_STATUSES = {"P", "HD", "WOP"}

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="attendance_records",
    )

    attendance_date = models.DateField(
        db_index=True,
    )

    status = models.CharField(
        max_length=5,
        choices=Status.choices,
        default=Status.PRESENT,
    )

    in_time = models.TimeField(
        blank=True,
        null=True,
    )

    out_time = models.TimeField(
        blank=True,
        null=True,
    )

    work_duration = models.DurationField(
        blank=True,
        null=True,
    )

    overtime_duration = models.DurationField(
        default=timedelta(0),
    )

    late_minutes = models.PositiveIntegerField(
        default=0,
    )

    early_leave_minutes = models.PositiveIntegerField(
        default=0,
    )

    applied_shift = models.CharField(
        max_length=40,
        blank=True,
        help_text="Shift used to measure late coming (roster / auto-detected / employee shift).",
    )

    shift_code = models.CharField(
        max_length=30,
        blank=True,
    )

    raw_status = models.CharField(
        max_length=20,
        blank=True,
    )

    raw_duration = models.CharField(
        max_length=20,
        blank=True,
    )

    raw_late_by = models.CharField(
        max_length=20,
        blank=True,
    )

    raw_early_by = models.CharField(
        max_length=20,
        blank=True,
    )

    raw_ot = models.CharField(
        max_length=20,
        blank=True,
    )

    missing_punch = models.BooleanField(
        default=False,
        help_text="Only IN or only OUT punch was found for the day.",
    )

    is_early_mark = models.BooleanField(
        default=False,
        help_text="Left before shift end - grace. Counts like a late mark.",
    )

    is_late_mark = models.BooleanField(
        default=False,
        help_text="Arrived after shift start + grace minutes.",
    )

    needs_review = models.BooleanField(
        default=False,
        help_text=(
            "Main office: less than a half session worked (IN after / OUT before the "
            "half-day split time). Marked Absent until HR decides."
        ),
    )

    extra_day_credit = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        default=0,
        help_text="0.5 / 1.0 day credited for working on weekly off or holiday.",
    )

    wfh_in_time = models.TimeField(
        blank=True,
        null=True,
        verbose_name="WFH punch in",
        help_text="Punch In pressed in the employee portal on a work-from-home day.",
    )

    wfh_out_time = models.TimeField(
        blank=True,
        null=True,
        verbose_name="WFH punch out",
    )

    work_from_home = models.BooleanField(
        default=False,
        verbose_name="Work from home",
        help_text=(
            "Main office only: the day (or half of it) was worked from home "
            "under an approved work-from-home request."
        ),
    )

    class Source(models.TextChoices):
        EXCEL = "EXCEL", "Day-level import (legacy)"
        PUNCH = "PUNCH", "Device punches / punch file"
        MANUAL = "MANUAL", "Manual entry"

    source = models.CharField(
        max_length=10,
        choices=Source.choices,
        default=Source.EXCEL,
        help_text="Where this day's attendance came from.",
    )

    punch_count = models.PositiveSmallIntegerField(
        default=0,
        help_text="Number of biometric punches used (live punch source only).",
    )

    manual_override = models.BooleanField(
        default=False,
        help_text=(
            "Set when HR corrects this record by hand. Re-imports and "
            "rule recalculation will NOT overwrite it."
        ),
    )

    remarks = models.CharField(
        max_length=255,
        blank=True,
    )

    source_import = models.ForeignKey(
        AttendanceImport,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="attendance_records",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = ["-attendance_date", "employee__emp_id"]
        indexes = [
            models.Index(fields=["attendance_date", "status"], name="att_date_status"),
            models.Index(fields=["needs_review", "attendance_date"], name="att_review_date"),
            models.Index(fields=["employee", "source"], name="att_emp_source"),
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["employee", "attendance_date"],
                name="unique_employee_attendance_date",
            ),
            models.CheckConstraint(
                condition=Q(late_minutes__gte=0),
                name="attendance_late_minutes_positive",
            ),
            models.CheckConstraint(
                condition=Q(early_leave_minutes__gte=0),
                name="attendance_early_minutes_positive",
            ),
        ]

    def __str__(self):
        return (
            f"{self.employee.emp_id} - "
            f"{self.attendance_date}"
        )

    def clean(self):
        errors = {}

        # if self.employee_id and self.attendance_date:
        #     if self.attendance_date < self.employee.joining_date:
        #         errors["attendance_date"] = (
        #             "Attendance cannot be before joining date."
        #         )

        if self.late_minutes < 0:
            errors["late_minutes"] = (
                "Late minutes cannot be negative."
            )

        if self.early_leave_minutes < 0:
            errors["early_leave_minutes"] = (
                "Early-leave minutes cannot be negative."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def duration_hours(self):
        if not self.work_duration:
            return 0

        return round(
            self.work_duration.total_seconds() / 3600,
            2,
        )

    @property
    def overtime_hours(self):
        if not self.overtime_duration:
            return 0

        return round(
            self.overtime_duration.total_seconds() / 3600,
            2,
        )


class EmployeeWeeklyOff(models.Model):
    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name="weekly_off_dates",
    )

    off_date = models.DateField()

    reason = models.CharField(
        max_length=100,
        default="Weekly Off",
    )

    class Meta:
        ordering = ["off_date"]

        constraints = [
            models.UniqueConstraint(
                fields=["employee", "off_date"],
                name="unique_employee_weekly_off_date",
            ),
        ]

    def __str__(self):
        return (
            f"{self.employee.emp_id} - "
            f"{self.off_date}"
        )

    def clean(self):
        if not self.employee_id or not self.off_date:
            return

        if self.off_date < self.employee.joining_date:
            raise ValidationError(
                "Weekly off cannot be before joining date."
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)



class EmployeeImport(models.Model):
    """
    Temporary model to store uploaded employee Excel files.
    Files are automatically deleted after processing.
    """

    class Status(models.TextChoices):
        PROCESSING = "PROCESSING", "Processing"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    file = models.FileField(
        upload_to="employee_imports/%Y/%m/",
        storage=encrypted_upload_storage,
        help_text="Upload Excel file (.xls or .xlsx) with employee data.",
    )

    original_filename = models.CharField(
        max_length=255,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PROCESSING,
    )

    total_rows = models.PositiveIntegerField(
        default=0,
    )

    imported_rows = models.PositiveIntegerField(
        default=0,
    )

    skipped_rows = models.PositiveIntegerField(
        default=0,
    )

    error_message = models.TextField(
        blank=True,
        null=True,
    )

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )

    uploaded_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = ["-uploaded_at"]

        permissions = [
            ("import_employees", "Can bulk import employees"),
        ]

        constraints = [
            models.CheckConstraint(
                condition=Q(total_rows__gte=0),
                name="employee_import_total_rows_positive",
            ),
            models.CheckConstraint(
                condition=Q(imported_rows__gte=0),
                name="employee_import_imported_rows_positive",
            ),
            models.CheckConstraint(
                condition=Q(skipped_rows__gte=0),
                name="employee_import_skipped_rows_positive",
            ),
        ]

    def __str__(self):
        return self.original_filename or self.file.name

    def delete_file(self):
        """
        Delete the physical file from storage.
        Call this after processing to save disk space.
        """
        if self.file and self.file.name:
            try:
                if self.file.storage.exists(self.file.name):
                    self.file.storage.delete(self.file.name)
            except Exception:
                pass

    def clean(self):
        errors = {}

        if self.imported_rows > self.total_rows:
            errors["imported_rows"] = (
                "Imported rows cannot exceed total rows."
            )

        if self.skipped_rows > self.total_rows:
            errors["skipped_rows"] = (
                "Skipped rows cannot exceed total rows."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def file_size(self):
        """
        Return file size in bytes, or None if file is missing.
        """
        if not self.file:
            return None

        try:
            return self.file.size
        except FileNotFoundError:
            return None

    @property
    def file_exists(self):
        """
        Return True if the file exists on storage.
        """
        if not self.file or not self.file.name:
            return False

        try:
            return self.file.storage.exists(self.file.name)
        except Exception:
            return False


class EmployeeLogin(models.Model):
    employee = models.OneToOneField(
        "Employee",
        on_delete=models.CASCADE,
        related_name="login_account",
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="employee_login_profile",
    )

    username = models.CharField(
        max_length=150,
        unique=True,
        editable=False,
    )

    is_enabled = models.BooleanField(
        default=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        verbose_name = "Employee Login"
        verbose_name_plural = "Employee Logins"
        ordering = ["employee__name"]

    def __str__(self):
        return f"{self.employee} - {self.username}"

class Holiday(models.Model):
    """Company holiday calendar. Leave location empty for all locations."""

    holiday_date = models.DateField(db_index=True)

    name = models.CharField(max_length=120)

    location = models.ForeignKey(
        Location,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="holidays",
        help_text="Leave blank if the holiday applies to every location.",
    )

    is_paid = models.BooleanField(default=True)

    class Meta:
        ordering = ["holiday_date"]
        constraints = [
            models.UniqueConstraint(
                fields=["holiday_date", "location"],
                name="unique_holiday_per_location",
            ),
        ]

    def __str__(self):
        where = self.location.name if self.location_id else "All locations"
        return f"{self.holiday_date} - {self.name} ({where})"


class HRPolicy(models.Model):
    """
    Single row of company-wide HR / payroll rules.

    Every rule differs from organisation to organisation, so nothing is
    hard-coded: working hours, grace, late marks, half days, overtime,
    bonus and statutory deductions all live here and are edited on the
    "Policy Settings" page. The defaults are neutral starting values
    (8-hour day for office and branch staff, 9-hour day for plant staff,
    10 minutes grace, 3 late marks = half a day, no late fine).
    Use HRPolicy.get_solo() to read it.
    """

    class SalaryDaysBasis(models.TextChoices):
        FIXED = "FIXED", "Fixed number of days (e.g. 30 or 26)"
        CALENDAR = "CALENDAR", "Actual days in the month (28-31)"

    class MissingPunchAction(models.TextChoices):
        HALF_DAY = "HD", "Mark Half Day"
        ABSENT = "A", "Mark Absent"
        PRESENT = "P", "Mark Present"

    class WeeklyOffWork(models.TextChoices):
        EXTRA_DAY = "EXTRA_DAY", "Pay extra day's salary"
        OVERTIME = "OVERTIME", "Pay hours as overtime"
        COMP_OFF = "COMP_OFF", "Give comp-off (no extra pay)"
        NONE = "NONE", "Nothing extra"

    class BonusPayout(models.TextChoices):
        FIXED_MONTH = "FIXED_MONTH", "Once a year in a fixed month"
        ANNIVERSARY = "ANNIVERSARY", "Once a year in joining-anniversary month"
        MONTHLY = "MONTHLY", "1/12th every month"

    class PTMode(models.TextChoices):
        EMPLOYEE_AMOUNT = "EMPLOYEE", "Use amount set on each employee"
        MAHARASHTRA = "MH_SLAB", "Maharashtra slab on earned gross"

    company_name = models.CharField(
        verbose_name="Organisation name",
        max_length=150,
        blank=True,
        default="",
        help_text=(
            "Full registered organisation name - shown in the menu and printed on payslips. "
            "Empty = ORG_NAME from the .env file."
        ),
    )

    company_tagline = models.CharField(
        max_length=150,
        blank=True,
        default="",
        help_text="Small line under the organisation name on payslips.",
    )

    company_address = models.TextField(
        blank=True,
        help_text="Optional address printed under the organisation name on payslips.",
    )

    # ---------------- Attendance rules ----------------
    half_day_below_hours = models.DecimalField(
        max_digits=4, decimal_places=2, default=4,
        help_text="Worked hours below this = Half Day. Default 4 (half of an 8-hour day).",
    )
    absent_below_hours = models.DecimalField(
        max_digits=4, decimal_places=2, default=0,
        help_text="Worked hours below this = Absent. 0 = rule switched off.",
    )
    missing_punch_action = models.CharField(
        max_length=2,
        choices=MissingPunchAction.choices,
        default=MissingPunchAction.HALF_DAY,
        help_text="Only IN or only OUT punch.",
    )
    trust_device_weekly_off = models.BooleanField(
        default=True,
        help_text=(
            "Use WO / WOP from the biometric report (rotational offs). "
            "The shift's fixed weekly-off day is only used when the device "
            "gives no status."
        ),
    )
    late_marks_per_half_day = models.PositiveSmallIntegerField(
        verbose_name="Late / early marks per half day (main office)",
        default=3,
        help_text=(
            "Every N late-coming or early-going marks in a month = 0.5 day cut "
            "(3 = 3rd mark half day, 6th mark full day ...). Not used for branch / "
            "plant staff. 0 = off. Default 3."
        ),
    )
    office_grace_minutes = models.PositiveSmallIntegerField(
        verbose_name="Main office: daily grace (minutes)",
        default=10,
        help_text="IN after office start time + these minutes = late mark.",
    )
    office_weekly_off_day = models.PositiveSmallIntegerField(
        verbose_name="Main office: weekly off",
        choices=[
            (0, "Monday"), (1, "Tuesday"), (2, "Wednesday"), (3, "Thursday"),
            (4, "Friday"), (5, "Saturday"), (6, "Sunday"),
        ],
        default=6,
    )
    office_permissions_per_month = models.PositiveSmallIntegerField(
        verbose_name="Main office: permissions per month",
        default=0,
        help_text="Times a month main office staff may come late / leave early without a mark. Default 0."
    )
    office_permission_minutes = models.PositiveSmallIntegerField(
        verbose_name="Main office: permission length (minutes)",
        default=60,
        help_text="Late coming / early going within this many minutes uses a permission instead of a mark.",
    )
    office_half_day_split = models.TimeField(
        verbose_name="Main office: half-day split time",
        null=True,
        blank=True,
        default=None,
        help_text=(
            "Blank = the middle of the office day (e.g. 13:00 for 09:00-17:00). "
            "First half = office start to this time, second half = this time to office end. "
            "No grace on this time: IN after it or OUT before it = less than a half day "
            "(marked Absent and flagged for HR to review)."
        ),
    )
    office_half_day_after_minutes = models.PositiveSmallIntegerField(
        verbose_name="Main office: half day if late / early by more than (minutes)",
        default=120,
        help_text=(
            "Late coming or early going up to this many minutes = a late / early mark. "
            "More than this = Half Day (no mark). 0 = off (old 5-hour rule)."
        ),
    )

    class WFHAttendanceMode(models.TextChoices):
        LOGIN = "LOGIN", "Punch in / punch out from the employee portal (same rules as office)"
        APPROVAL = "APPROVAL", "Approval only (approved day = Present, punching optional)"

    wfh_attendance_mode = models.CharField(
        max_length=10,
        choices=WFHAttendanceMode.choices,
        default=WFHAttendanceMode.LOGIN,
        verbose_name="Work from home attendance",
        help_text=(
            "Punch in / out: on an approved WFH day the employee presses Punch In and Punch "
            "Out in the portal (signing in to the portal alone does not count); those times "
            "are judged like office biometric punches (late marks, half day). No punch = "
            "Absent (flagged for HR). Approval only: the approved day is Present (Half Day "
            "for a half-day request) whether or not they punch."
        ),
    )
    late_minutes_from_shift_start = models.BooleanField(
        default=True,
        help_text=(
            "If late beyond grace, count late minutes from shift start "
            "(not from start + grace)."
        ),
    )
    per_minute_late_deduction = models.BooleanField(
        default=False,
        help_text=(
            "Also apply the Rs./minute late & early deduction set on each "
            "shift rule."
        ),
    )
    sandwich_rule = models.BooleanField(
        default=False,
        help_text=(
            "Weekly off / holiday between two absent days is also "
            "counted as absent."
        ),
    )
    unmarked_days_as_absent = models.BooleanField(
        default=False,
        help_text=(
            "Days with no attendance record in a month are treated as "
            "absent. Keep off until the full month is imported."
        ),
    )

    # ---------------- Weekly off / holiday work ----------------
    weekly_off_work = models.CharField(
        verbose_name="Working on weekly off / holiday",
        max_length=10,
        choices=WeeklyOffWork.choices,
        default=WeeklyOffWork.EXTRA_DAY,
        help_text="Working on weekly off / holiday (WOP).",
    )

    # ---------------- Salary ----------------
    salary_days_basis = models.CharField(
        max_length=10,
        choices=SalaryDaysBasis.choices,
        default=SalaryDaysBasis.CALENDAR,
        help_text=(
            "Actual days: July/August = 31, June = 30, February = 28/29. "
            "Per-day rate = CTC / days in that month."
        ),
    )
    fixed_salary_days = models.PositiveSmallIntegerField(
        default=30,
        help_text="Per-day rate = CTC / this number (when basis is Fixed).",
    )
    pay_overtime = models.BooleanField(
        default=False,
        help_text=(
            "Pay daily/weekly overtime from shift rules. "
            "Hourly rate = per-day rate / shift required hours x OT multiplier."
        ),
    )

    # ---------------- Branch / plant staff ----------------
    ops_shift_hours = models.DecimalField(
        verbose_name="Branch / store: daily working hours",
        max_digits=4, decimal_places=2, default=8,
        help_text=(
            "Hours in one branch / store shift. Also the hours credited for a paid off "
            "and the daily base for monthly overtime. Default 8."
        ),
    )
    plant_shift_hours = models.DecimalField(
        verbose_name="Plant / site: daily working hours",
        max_digits=4, decimal_places=2, default=9,
        help_text=(
            "Hours in one plant / site shift. Also the hours credited for a paid off "
            "and the daily base for monthly overtime. Default 9."
        ),
    )
    ops_paid_offs_per_month = models.PositiveSmallIntegerField(
        verbose_name="Branch / plant: paid offs per month",
        default=4,
    )
    ops_days_per_paid_off = models.PositiveSmallIntegerField(
        verbose_name="Branch / plant: days worked per paid off",
        default=6,
        help_text=(
            "1 paid off per this many days worked (default 6: offs after 6, 12, 18 days). "
            "The last off needs (days in month - paid offs) days worked."
        ),
    )
    ops_overtime = models.BooleanField(
        verbose_name="Branch / plant: pay overtime on monthly hours",
        default=True,
        help_text=(
            "Overtime = hours above (days in month x shift hours) = 300 h / 310 h, "
            "counting worked hours + shift hours for each paid off. "
            "Rate per hour = CTC / 300 or 310."
        ),
    )
    factory_missing_punch_hours = models.DecimalField(
        verbose_name="Plant: hours for a missing-punch half day",
        max_digits=4, decimal_places=2, default=Decimal("4.5"),
        help_text=(
            "Only IN or only OUT punch = half day. For plant staff that day also "
            "counts this many hours towards the monthly hours (overtime). "
            "Branch staff: 0 h (worked time unknown). Default 4.5 (half of 9)."
        ),
    )
    factory_max_shift_hours = models.DecimalField(
        verbose_name="Factory: longest shift (hours)",
        max_digits=4, decimal_places=1, default=16,
        help_text=(
            "Factory works 24 hours: an IN today and OUT tomorrow is one working day "
            "(the day of the IN). A punch later than this after the IN starts a new day."
        ),
    )
    factory_break_minutes = models.PositiveSmallIntegerField(
        verbose_name="Factory: break gap (minutes)",
        default=120,
        help_text="Punches closer than this after an OUT are a break inside the same shift.",
    )
    ops_late_fine = models.DecimalField(
        verbose_name="Branch / plant: late / early fine (Rs. per day)",
        help_text="Charged for every late-coming day and every early-going day. 0 = no fine (default).",
        max_digits=8, decimal_places=2, default=0,
    )
    ops_grace_minutes = models.PositiveSmallIntegerField(
        verbose_name="Branch / plant: daily grace (minutes)",
        default=10,
    )
    ops_middle_shift_start = models.TimeField(
        verbose_name="Middle shift start (all branches)", default=time(10, 0),
    )
    ops_middle_shift_end = models.TimeField(
        verbose_name="Middle shift end (all branches)", default=time(18, 0),
    )
    ops_holidays_off = models.BooleanField(
        verbose_name="Branch / plant: company holidays are off",
        default=False,
        help_text="Normally off: outlets and factory work on holidays.",
    )

    # ---------------- Payslip email ----------------
    onroll_email_host = models.CharField(
        verbose_name="Payroll staff: SMTP server", max_length=120, default="smtp.gmail.com", blank=True,
    )
    onroll_email_port = models.PositiveIntegerField(verbose_name="Payroll staff: SMTP port", default=587)
    onroll_email_user = models.CharField(
        verbose_name="Payroll staff: organisation email address", max_length=150, blank=True,
        help_text="Email used to send payroll payslips (with organisation details).",
    )
    # The SMTP passwords are NOT stored here - they live in the .env file
    # (ONROLL_EMAIL_PASSWORD / OFFROLL_EMAIL_PASSWORD).
    onroll_email_use_tls = models.BooleanField(verbose_name="Payroll staff: use TLS", default=True)
    onroll_sender_name = models.CharField(
        verbose_name="Payroll staff: sender name", max_length=100, blank=True,
        help_text="Empty = organisation name.",
    )
    offroll_email_host = models.CharField(
        verbose_name="Contract staff: SMTP server", max_length=120, default="smtp.gmail.com", blank=True,
    )
    offroll_email_port = models.PositiveIntegerField(verbose_name="Contract staff: SMTP port", default=587)
    offroll_email_user = models.CharField(
        verbose_name="Contract staff: second email address", max_length=150, blank=True,
        help_text="Second email for contract slips. Slip and email carry no organisation details.",
    )
    offroll_email_use_tls = models.BooleanField(verbose_name="Contract staff: use TLS", default=True)
    offroll_sender_name = models.CharField(
        verbose_name="Contract staff: sender name", max_length=100, blank=True, default="Salary Slip",
    )

    # ---------------- Statutory ----------------
    pt_mode = models.CharField(
        verbose_name="PT mode",
        max_length=10,
        choices=PTMode.choices,
        default=PTMode.EMPLOYEE_AMOUNT,
    )
    pt_february_amount = models.DecimalField(
        verbose_name="PT February amount",
        max_digits=8, decimal_places=2, default=300,
        help_text="PT in February for employees who pay PT (Maharashtra = 300).",
    )
    esic_wage_limit = models.DecimalField(
        verbose_name="ESIC wage limit",
        max_digits=10, decimal_places=2, default=21000,
        help_text="ESIC is deducted only when monthly CTC is at or below this. 0 = no limit.",
    )

    # ---------------- Bonus ----------------
    bonus_payout = models.CharField(
        max_length=12,
        choices=BonusPayout.choices,
        default=BonusPayout.FIXED_MONTH,
    )
    bonus_payout_month = models.PositiveSmallIntegerField(
        default=10,
        help_text="Month number (1-12) used when payout is 'fixed month'. 10 = October.",
    )
    bonus_eligibility_months = models.PositiveSmallIntegerField(
        default=12,
        help_text="Months of service needed before bonus is paid.",
    )
    bonus_months_of_ctc = models.DecimalField(
        verbose_name="Bonus (months of CTC)",
        max_digits=4, decimal_places=2, default=1,
        help_text=(
            "Automatic yearly bonus = this x monthly CTC (used when the "
            "employee's yearly bonus field is 0)."
        ),
    )

    # ---------------- Leave quotas (per calendar year) ----------------
    casual_leave_quota = models.PositiveSmallIntegerField(
        default=0, help_text="0 = no limit checked.",
    )
    sick_leave_quota = models.PositiveSmallIntegerField(
        default=0, help_text="0 = no limit checked.",
    )
    earned_leave_quota = models.PositiveSmallIntegerField(
        default=0, help_text="0 = no limit checked.",
    )

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "HR Policy"
        verbose_name_plural = "HR Policy"

    def __str__(self):
        return "HR Policy"

    def clean(self):
        errors = {}
        if not 1 <= (self.bonus_payout_month or 0) <= 12:
            errors["bonus_payout_month"] = "Month must be between 1 and 12."
        if self.salary_days_basis == self.SalaryDaysBasis.FIXED and not (
            1 <= (self.fixed_salary_days or 0) <= 31
        ):
            errors["fixed_salary_days"] = "Must be between 1 and 31."
        if (
            self.absent_below_hours
            and self.half_day_below_hours
            and self.absent_below_hours > self.half_day_below_hours
        ):
            errors["absent_below_hours"] = (
                "Absent threshold cannot be higher than the half-day threshold."
            )
        if errors:
            raise ValidationError(errors)

    BRANDING_CACHE_KEY = "hrm:branding"

    def save(self, *args, **kwargs):
        self.pk = 1  # singleton
        self.full_clean()
        super().save(*args, **kwargs)
        from django.core.cache import cache

        cache.delete(self.BRANDING_CACHE_KEY)

    def delete(self, *args, **kwargs):
        raise ValidationError("HR Policy cannot be deleted.")

    # Fields that "Restore default rules" never touches: organisation identity
    # and payslip e-mail settings.
    RESET_KEEP_PREFIXES = ("company_", "onroll_", "offroll_")
    RESET_KEEP_FIELDS = {"id", "updated_at"}

    def reset_rules_to_defaults(self):
        """
        Put every HR rule back to its neutral default (8-hour office / branch
        day, 9-hour plant day, 10 min grace, 3 marks = half day, no fine ...).
        Organisation name, address and e-mail settings are kept.
        Returns the names of the fields that changed.
        """
        changed = []
        for field in self._meta.concrete_fields:
            name = field.name
            if name in self.RESET_KEEP_FIELDS or name.startswith(self.RESET_KEEP_PREFIXES):
                continue
            if not field.has_default():
                continue
            default = field.get_default()
            if getattr(self, name) != default:
                setattr(self, name, default)
                changed.append(name)
        if changed:
            self.save()
        return changed

    @property
    def display_name(self):
        """Organisation name: Policy Settings page first, then ORG_NAME from .env."""
        return (self.company_name or "").strip() or getattr(settings, "ORG_NAME", "")

    @classmethod
    def get_solo(cls):
        obj = cls.objects.filter(pk=1).first()
        if obj is None:
            obj = cls(pk=1)
            obj.save()
        return obj

    def leave_quota_for(self, leave_type):
        return {
            "CASUAL": self.casual_leave_quota,
            "SICK": self.sick_leave_quota,
            "EARNED": self.earned_leave_quota,
        }.get(leave_type, 0)



# =====================================================================
# BIOMETRIC INTEGRATION (eSSL / ZKTeco)
# =====================================================================

class BiometricSettings(models.Model):
    """
    Single row holding the biometric integration configuration.

    Three independent ways to receive punches (any combination):
      1. PULL  - BeeProton PeopleDesk calls the vendor API (eSSL eBioserver /
                 eTimeTrackLite Web SOAP "GetTransactionsLog", or any JSON
                 REST API) on a schedule / "Sync now" button.
      2. PUSH  - eSSL devices send punches directly to BeeProton PeopleDesk using the ADMS
                 "Cloud server" protocol (/iclock/cdata).
      3. API   - any other system POSTs punches to /api/v1/punches/ with
                 the inbound API key.
    The monthly Excel import keeps working exactly as before.
    """

    class Provider(models.TextChoices):
        NONE = "NONE", "No vendor API (pull disabled)"
        ESSL_SOAP = "ESSL_SOAP", "eSSL eBioserver / eTimeTrackLite Web (SOAP GetTransactionsLog)"
        JSON_REST = "JSON_REST", "Generic JSON REST API"

    provider = models.CharField(
        max_length=12, choices=Provider.choices, default=Provider.NONE,
    )
    api_url = models.CharField(
        max_length=300, blank=True,
        verbose_name="API URL",
        help_text=(
            "eSSL SOAP: e.g. http://192.168.0.10:81/iclock/WebAPIService.asmx  |  "
            "JSON REST: full URL, may contain {from}, {to}, {serial}, {api_key} "
            "placeholders, e.g. https://host/api/GetAttendanceBetweenDates?AppKey={api_key}&StartDate={from}&EndDate={to}"
        ),
    )
    api_username = models.CharField(max_length=150, blank=True, verbose_name="API username")
    # API password / API key / inbound API key are secrets: they are read from
    # the .env file (BIOMETRIC_API_PASSWORD, BIOMETRIC_API_KEY,
    # BIOMETRIC_INBOUND_API_KEY) and never stored in the database.
    api_date_format = models.CharField(
        max_length=40, default="%Y-%m-%d %H:%M:%S",
        verbose_name="API date format",
        help_text="Format used to SEND from/to dates to the vendor API (Python strftime).",
    )
    api_timeout_seconds = models.PositiveSmallIntegerField(default=60, verbose_name="API timeout (seconds)")

    # JSON REST field mapping (ignored for eSSL SOAP)
    json_code_field = models.CharField(max_length=60, default="EmployeeCode")
    json_time_field = models.CharField(
        max_length=60, default="LogDate",
        help_text="Field with the punch date+time.",
    )
    json_direction_field = models.CharField(max_length=60, default="Direction", blank=True)
    json_serial_field = models.CharField(max_length=60, default="SerialNumber", blank=True)

    sync_lookback_days = models.PositiveSmallIntegerField(
        default=2,
        help_text="Each sync re-reads punches from this many days back (catches late uploads).",
    )

    # ---- attendance building ----
    auto_build_attendance = models.BooleanField(
        default=True,
        help_text="Create/update daily attendance from punches automatically after every sync/push.",
    )
    mark_absent_without_punch = models.BooleanField(
        default=True,
        help_text=(
            "Past days with no punch become Absent / Weekly Off / Holiday / Leave "
            "- only for employees whose location has an approved device or who "
            "have punched before (so staff not on biometric are not marked absent)."
        ),
    )
    duplicate_punch_minutes = models.PositiveSmallIntegerField(
        default=2,
        help_text="Punches by the same person within this many minutes count as one.",
    )
    overnight_cutoff_hours = models.PositiveSmallIntegerField(
        default=4,
        help_text=(
            "Night shifts: punches up to this many hours after the shift end "
            "belong to the previous day's shift."
        ),
    )

    # ---- device push (ADMS) ----
    adms_enabled = models.BooleanField(
        default=False,
        verbose_name="Accept device push (ADMS)",
        help_text=(
            "Set device Comm > Cloud Server / ADMS to this BeeProton PeopleDesk server's address. "
            "New devices appear below and must be approved before their punches are used."
        ),
    )

    # ---- inbound REST API ----
    inbound_api_enabled = models.BooleanField(
        default=False,
        verbose_name="Enable BeeProton PeopleDesk REST API",
        help_text="Lets other systems push punches / read attendance with the key below.",
    )

    # ---- status ----
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_ok = models.BooleanField(default=False)
    last_sync_message = models.TextField(blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Biometric Settings"
        verbose_name_plural = "Biometric Settings"
        permissions = [
            ("manage_biometric", "Can configure and run biometric integration"),
        ]

    def __str__(self):
        return "Biometric Settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    # ---- secrets from .env ----
    @property
    def api_password(self):
        return getattr(settings, "BIOMETRIC_API_PASSWORD", "")

    @property
    def api_key(self):
        return getattr(settings, "BIOMETRIC_API_KEY", "")

    @property
    def inbound_api_key(self):
        return getattr(settings, "BIOMETRIC_INBOUND_API_KEY", "")

    @property
    def inbound_api_key_hint(self):
        key = self.inbound_api_key
        return f"{key[:4]}...{key[-4:]}" if len(key) >= 12 else ""

    @classmethod
    def get_solo(cls):
        obj = cls.objects.filter(pk=1).first()
        if obj is None:
            obj = cls(pk=1)
            obj.save()
        return obj


class BiometricDevice(models.Model):
    name = models.CharField(max_length=120, blank=True)
    serial_number = models.CharField(max_length=60, unique=True)
    location = models.ForeignKey(
        Location, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="biometric_devices",
    )
    is_approved = models.BooleanField(
        default=True,
        help_text="Punches from unapproved devices are stored but not used for attendance.",
    )
    pull_via_api = models.BooleanField(
        default=True,
        help_text="Include this serial number when pulling from the vendor API.",
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    last_punch_at = models.DateTimeField(null=True, blank=True)
    firmware_info = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["location__name", "name", "serial_number"]

    def __str__(self):
        return f"{self.name or 'Device'} ({self.serial_number})"


class PunchLog(models.Model):
    """One raw biometric punch, exactly as received."""

    class Direction(models.TextChoices):
        IN = "IN", "In"
        OUT = "OUT", "Out"
        UNKNOWN = "", "Unknown"

    class Source(models.TextChoices):
        API_PULL = "API_PULL", "Vendor API pull"
        ADMS_PUSH = "ADMS", "Device push (ADMS)"
        REST_PUSH = "REST", "BeeProton PeopleDesk REST API"
        MANUAL = "MANUAL", "Manual"
        WFH = "WFH", "Work from home (portal punch)"
        FILE = "FILE", "File import (punch log / ATTLOG)"

    employee_code = models.CharField(max_length=30, db_index=True)
    employee = models.ForeignKey(
        Employee, on_delete=models.CASCADE, null=True, blank=True,
        related_name="punches",
        help_text="Empty when the code does not match any employee yet.",
    )
    punch_time = models.DateTimeField(db_index=True)
    direction = models.CharField(max_length=3, choices=Direction.choices, blank=True, default="")
    device = models.ForeignKey(
        BiometricDevice, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="punches",
    )
    device_serial = models.CharField(max_length=60, blank=True)
    source = models.CharField(max_length=10, choices=Source.choices)
    raw = models.CharField(max_length=500, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-punch_time"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee_code", "punch_time", "device_serial"],
                name="unique_punch",
            ),
        ]
        indexes = [models.Index(fields=["employee", "punch_time"])]

    def __str__(self):
        return f"{self.employee_code} {self.punch_time:%Y-%m-%d %H:%M} {self.direction}"


class PunchSyncRun(models.Model):
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=20)
    triggered_by = models.CharField(max_length=150, blank=True)
    ok = models.BooleanField(default=False)
    fetched = models.PositiveIntegerField(default=0)
    new_punches = models.PositiveIntegerField(default=0)
    attendance_updated = models.PositiveIntegerField(default=0)
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.source} {self.started_at:%Y-%m-%d %H:%M} {'OK' if self.ok else 'FAILED'}"



# ---------------------------------------------------------------------
# Change history + backups (superuser only - see app/audit.py, admin.py)
# ---------------------------------------------------------------------

class AuditLog(models.Model):
    class Action(models.TextChoices):
        CREATE = "CREATE", "Added"
        UPDATE = "UPDATE", "Changed"
        DELETE = "DELETE", "Deleted"
        ACTION = "ACTION", "Action"
        LOGIN = "LOGIN", "Login"
        LOGOUT = "LOGOUT", "Logout"
        LOGIN_FAILED = "LOGIN_FAILED", "Failed login"
        BACKUP = "BACKUP", "Backup / download"

    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="When")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    username = models.CharField("Who", max_length=150, db_index=True)
    action = models.CharField(max_length=15, choices=Action.choices, db_index=True)
    model_label = models.CharField(max_length=100, blank=True, db_index=True)
    model_name = models.CharField("What", max_length=100, blank=True)
    object_id = models.CharField(max_length=64, blank=True, db_index=True)
    object_repr = models.CharField("Record", max_length=250, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=500, blank=True)
    ip_address = models.GenericIPAddressField("IP", null=True, blank=True)
    path = models.CharField("Page", max_length=250, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["model_label", "object_id", "-created_at"], name="audit_object_created"),
            models.Index(fields=["username", "-created_at"], name="audit_user_created"),
        ]
        verbose_name = "Change history"
        verbose_name_plural = "Change history"

    def __str__(self):
        return f"{self.created_at:%d %b %Y %H:%M} {self.username} {self.get_action_display()} {self.object_repr}"


class DataBackup(models.Model):
    class Kind(models.TextChoices):
        MANUAL = "MANUAL", "Manual (admin)"
        AUTO = "AUTO", "Automatic (scheduled)"

    file_name = models.CharField(max_length=200, unique=True)
    size_bytes = models.BigIntegerField(default=0)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.MANUAL)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.CharField(max_length=150, blank=True)
    note = models.CharField(max_length=250, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Data backup"
        verbose_name_plural = "Data backup & download"

    def __str__(self):
        return self.file_name

    @property
    def size_display(self):
        size = float(self.size_bytes or 0)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
            size /= 1024
        return f"{size:.1f} GB"


# ---------------------------------------------------------------------
# Recruitment tracker
# ---------------------------------------------------------------------

class RecruitmentAgency(models.Model):
    """Manpower / placement agency that sends candidate profiles."""

    name = models.CharField(max_length=150, unique=True)
    contact_person = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    fee_terms = models.CharField(
        "Fee / commission terms",
        max_length=200,
        blank=True,
        help_text="e.g. 8.33% of annual CTC, or Rs. 5,000 per joining, replacement within 90 days.",
    )
    is_active = models.BooleanField(
        "Active",
        default=True,
        help_text="Untick to stop using this agency. Old candidates stay linked to it.",
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Recruitment agency"
        verbose_name_plural = "Recruitment agencies"

    def __str__(self):
        return self.name


class JobOpening(models.Model):
    """
    An open position (job profile) the company is hiring for.

    Candidates are linked to an opening. When enough linked candidates have
    Joined to fill every vacancy, the opening closes automatically and records
    which agency (or direct hire) closed it and on which date.
    """

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        ON_HOLD = "ON_HOLD", "On hold"
        CLOSED = "CLOSED", "Closed (filled)"
        CANCELLED = "CANCELLED", "Cancelled"

    class Priority(models.TextChoices):
        HIGH = "HIGH", "High"
        MEDIUM = "MEDIUM", "Medium"
        LOW = "LOW", "Low"

    title = models.CharField("Position / job profile", max_length=120, db_index=True)
    location = models.ForeignKey(
        Location,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="job_openings",
        verbose_name="Location",
    )
    vacancies = models.PositiveSmallIntegerField(
        "No. of vacancies", default=1,
        help_text="How many people to hire for this opening.",
    )
    employment_type = models.CharField(
        max_length=10,
        choices=[("ON_ROLL", "Payroll staff"), ("OFF_ROLL", "Contract staff")],
        blank=True,
    )
    salary_min = models.DecimalField("Budget from (per month)", max_digits=10, decimal_places=2, null=True, blank=True)
    salary_max = models.DecimalField("Budget up to (per month)", max_digits=10, decimal_places=2, null=True, blank=True)
    experience = models.CharField("Experience required", max_length=80, blank=True)
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.MEDIUM)
    opened_on = models.DateField("Opened on", default=timezone.localdate, db_index=True)
    target_date = models.DateField("Fill by (target)", null=True, blank=True)
    assigned_agencies = models.ManyToManyField(
        "RecruitmentAgency",
        blank=True,
        related_name="assigned_openings",
        verbose_name="Shared with agencies",
    )
    description = models.TextField("Job description / requirements", blank=True)

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    closed_on = models.DateField(null=True, blank=True, db_index=True)
    closed_by_agency = models.ForeignKey(
        "RecruitmentAgency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="closed_openings",
        verbose_name="Closed by agency",
        help_text="Leave blank if filled directly (walk-in / referral).",
    )
    closed_by_candidate = models.ForeignKey(
        "Candidate",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Closed with candidate",
    )
    close_remarks = models.CharField("Closing remarks", max_length=250, blank=True)
    auto_closed = models.BooleanField(
        default=False,
        help_text="Closed automatically when the last vacancy was filled by a joined candidate.",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-opened_on", "-id"]
        verbose_name = "Job opening"
        verbose_name_plural = "Open positions"

    def __str__(self):
        where = f" - {self.location.name}" if self.location_id else ""
        return f"{self.title}{where}"

    # ---- helpers -----------------------------------------------------

    @property
    def is_active(self):
        return self.status in (self.Status.OPEN, self.Status.ON_HOLD)

    def joined_candidates(self):
        return self.candidates.filter(final_status=Candidate.FinalStatus.JOINED)

    @property
    def filled_count(self):
        cached = getattr(self, "filled", None)  # from .annotate(filled=...)
        return cached if cached is not None else self.joined_candidates().count()

    @property
    def remaining(self):
        return max(self.vacancies - self.filled_count, 0)

    @property
    def days_open(self):
        end = self.closed_on if self.closed_on and not self.is_active else timezone.localdate()
        return (end - self.opened_on).days if self.opened_on else None

    @property
    def closed_by_name(self):
        if self.status == self.Status.CANCELLED:
            return ""
        if self.status != self.Status.CLOSED:
            return ""
        return self.closed_by_agency.name if self.closed_by_agency_id else "Direct / walk-in"

    @property
    def is_overdue(self):
        return bool(self.is_active and self.target_date and self.target_date < timezone.localdate())

    def clean(self):
        errors = {}
        if not self.vacancies or self.vacancies < 1:
            errors["vacancies"] = "At least 1 vacancy."
        if self.salary_min is not None and self.salary_max is not None and self.salary_min > self.salary_max:
            errors["salary_max"] = "Budget 'up to' must be more than 'from'."
        if self.status in (self.Status.CLOSED, self.Status.CANCELLED):
            if not self.closed_on:
                errors["closed_on"] = "Enter the closing date."
            elif self.opened_on and self.closed_on < self.opened_on:
                errors["closed_on"] = "Closing date can't be before the opening date."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.is_active:
            # Re-opened: clear the closing details.
            self.closed_on = None
            self.closed_by_agency = None
            self.closed_by_candidate = None
            self.auto_closed = False
        elif self.status == self.Status.CANCELLED:
            self.closed_by_agency = None
            self.closed_by_candidate = None
        super().save(*args, **kwargs)

    def sync_with_hires(self):
        """
        Close when every vacancy is filled by a joined candidate (records the
        last hire's agency and joining date). Re-open an auto-closed opening if a
        hire is undone. Hand-closed / cancelled / on-hold openings are left alone.
        """
        hires = list(self.joined_candidates().select_related("agency").order_by("date_of_joining", "id"))
        if self.status == self.Status.OPEN and len(hires) >= self.vacancies:
            last = hires[-1]
            self.status = self.Status.CLOSED
            self.closed_on = last.date_of_joining or timezone.localdate()
            self.closed_by_agency = last.agency
            self.closed_by_candidate = last
            self.auto_closed = True
            self.save()
            return "closed"
        if self.status == self.Status.CLOSED and self.auto_closed and len(hires) < self.vacancies:
            self.status = self.Status.OPEN
            self.save()
            return "reopened"
        return None


class Candidate(models.Model):
    """
    One candidate profile in the recruitment tracker.

    Flow: Resume -> Screening -> Round 1 -> Round 2 -> Offer -> Joining.
    A candidate with no agency is a direct / walk-in / referral profile.
    """

    class Availability(models.TextChoices):
        IMMEDIATE = "IMMEDIATE", "Immediate"
        NOTICE = "NOTICE", "Notice period"

    class StageResult(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SELECTED = "SELECTED", "Selected"
        REJECTED = "REJECTED", "Rejected"

    class OfferStatus(models.TextChoices):
        NOT_OFFERED = "NOT_OFFERED", "Not offered yet"
        OFFERED = "OFFERED", "Offer made"
        ACCEPTED = "ACCEPTED", "Offer accepted"
        DECLINED = "DECLINED", "Offer declined"
        ON_HOLD = "ON_HOLD", "On hold"

    class FinalStatus(models.TextChoices):
        IN_PROCESS = "IN_PROCESS", "In process"
        JOINED = "JOINED", "Joined"
        NOT_JOINED = "NOT_JOINED", "Did not join"
        REJECTED = "REJECTED", "Rejected"
        ON_HOLD = "ON_HOLD", "On hold"

    # Interview stages in order (field name, label).
    STAGES = (
        ("resume_status", "Resume"),
        ("screening", "Screening"),
        ("round1", "Round 1"),
        ("round2", "Round 2"),
    )

    candidate_name = models.CharField(max_length=150)
    mobile_number = EncryptedCharField(max_length=20, blank=True)
    mobile_hash = models.CharField(max_length=64, blank=True, db_index=True, editable=False)
    email = EncryptedEmailField(blank=True)
    position = models.CharField(max_length=120, db_index=True)
    location = models.ForeignKey(
        Location,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="candidates",
        verbose_name="Hiring for (location)",
    )
    opening = models.ForeignKey(
        JobOpening,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="candidates",
        verbose_name="Applied for (opening)",
    )
    agency = models.ForeignKey(
        RecruitmentAgency,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="candidates",
        verbose_name="By agency",
        help_text="Leave blank for direct / walk-in / referral candidates.",
    )
    received_on = models.DateField(
        "Profile received on",
        default=timezone.localdate,
        db_index=True,
    )

    expected_salary = models.DecimalField(
        "Expected salary (per month)",
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    availability = models.CharField(
        max_length=10,
        choices=Availability.choices,
        default=Availability.IMMEDIATE,
    )
    notice_period_days = models.PositiveSmallIntegerField(
        "Notice period (days)",
        null=True,
        blank=True,
        help_text="Only when availability is Notice period.",
    )

    resume_status = models.CharField(
        "Resume status", max_length=10,
        choices=StageResult.choices, default=StageResult.PENDING,
    )
    screening = models.CharField(
        max_length=10, choices=StageResult.choices, default=StageResult.PENDING,
    )
    round1 = models.CharField(
        "Round 1", max_length=10, choices=StageResult.choices, default=StageResult.PENDING,
    )
    round2 = models.CharField(
        "Round 2", max_length=10, choices=StageResult.choices, default=StageResult.PENDING,
    )

    status = models.CharField(
        "Offer status",
        max_length=12,
        choices=OfferStatus.choices,
        default=OfferStatus.NOT_OFFERED,
    )
    offered_salary = models.DecimalField(
        "Offered salary (per month)",
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    date_of_joining = models.DateField(null=True, blank=True)
    final_status = models.CharField(
        max_length=12,
        choices=FinalStatus.choices,
        default=FinalStatus.IN_PROCESS,
        db_index=True,
    )
    remarks = models.TextField(blank=True)

    employee = models.OneToOneField(
        "Employee",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recruitment_candidate",
        help_text="Filled automatically when the employee record is created from this candidate.",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-received_on", "-id"]
        indexes = [
            models.Index(fields=["final_status", "received_on"], name="cand_final_received"),
            models.Index(fields=["agency", "received_on"], name="cand_agency_received"),
        ]
        verbose_name = "Candidate"
        verbose_name_plural = "Recruitment tracker"

    def __str__(self):
        return f"{self.candidate_name} - {self.position}"

    # ---- helpers -----------------------------------------------------

    @property
    def source_name(self):
        return self.agency.name if self.agency_id else "Direct"

    @property
    def stage_values(self):
        return [getattr(self, field) for field, _ in self.STAGES]

    @property
    def rejected_at(self):
        """Label of the first stage where the candidate was rejected, else None."""
        for field, label in self.STAGES:
            if getattr(self, field) == self.StageResult.REJECTED:
                return label
        return None

    @property
    def current_stage(self):
        """Short text for where the candidate stands right now."""
        if self.final_status == self.FinalStatus.JOINED:
            return "Joined"
        if self.final_status != self.FinalStatus.IN_PROCESS:
            return self.get_final_status_display()
        if self.status != self.OfferStatus.NOT_OFFERED:
            return self.get_status_display()
        for field, label in self.STAGES:
            if getattr(self, field) == self.StageResult.PENDING:
                return f"{label} pending"
        return "Ready for offer"

    def clean(self):
        errors = {}
        R = self.StageResult

        if self.availability == self.Availability.IMMEDIATE:
            self.notice_period_days = None

        # A later stage can't be decided when an earlier stage is not "Selected".
        previous_ok = True
        previous_label = None
        for field, label in self.STAGES:
            value = getattr(self, field)
            if not previous_ok and value != R.PENDING:
                errors[field] = (
                    f"{label} can be marked only after {previous_label} is Selected."
                )
            previous_ok = value == R.SELECTED
            previous_label = label

        if self.final_status == self.FinalStatus.JOINED:
            if not self.date_of_joining:
                errors["date_of_joining"] = "Enter the date of joining for a joined candidate."
            if self.rejected_at:
                errors["final_status"] = (
                    f"Candidate was rejected at {self.rejected_at}; can't be marked Joined."
                )

        for field in ("expected_salary", "offered_salary"):
            value = getattr(self, field)
            if value is not None and value < 0:
                errors[field] = "Salary can't be negative."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Rejected at any stage -> final status Rejected (unless HR set another final status).
        if self.final_status == self.FinalStatus.IN_PROCESS and self.rejected_at:
            self.final_status = self.FinalStatus.REJECTED
        # Offer declined -> did not join.
        if (
            self.final_status == self.FinalStatus.IN_PROCESS
            and self.status == self.OfferStatus.DECLINED
        ):
            self.final_status = self.FinalStatus.NOT_JOINED
        if self.availability == self.Availability.IMMEDIATE:
            self.notice_period_days = None
        if self.opening_id and not self.position:
            self.position = self.opening.title
        self.mobile_hash = phone_index(self.mobile_number)
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"mobile_hash"}
        super().save(*args, **kwargs)
        self._sync_openings({getattr(self, "_loaded_opening_id", None), self.opening_id})
        self._loaded_opening_id = self.opening_id

    def delete(self, *args, **kwargs):
        opening_id = self.opening_id
        result = super().delete(*args, **kwargs)
        self._sync_openings({opening_id})
        return result

    @classmethod
    def from_db(cls, db, field_names, values):
        obj = super().from_db(db, field_names, values)
        obj._loaded_opening_id = obj.__dict__.get("opening_id")
        return obj

    @staticmethod
    def _sync_openings(ids):
        """Auto close / re-open the opening(s) this candidate belongs (or belonged) to."""
        for opening in JobOpening.objects.filter(pk__in=[i for i in ids if i]):
            opening.sync_with_hires()
