"""
Monthly salary calculation.

`calculate_payroll(employee, year, month)` is the ONLY salary formula in
the project. The employee profile, the salary-slip PDF, the employee
portal and "Generate payroll" all call it, so the numbers always match.

Formula (all rules come from HRPolicy / ShiftRule / Employee):

  salary days   = HRPolicy.fixed_salary_days (30)  or  days in month
  per-day rate  = monthly CTC / salary days

  LOP days      = absent days
                + 0.5 x half days (incl. missing punch half days)
                + unpaid-leave (LOP) days
                + 0.5 x floor((late + early marks) / late_marks_per_half_day)
                + sandwich days (if enabled)
                + days before joining / after exit
                + unmarked days (if enabled)
  attendance deduction = LOP days x per-day rate   (capped at CTC)

  extra pay     = weekly-off/holiday work credit x per-day rate  (EXTRA_DAY)
                + overtime hours x hourly rate x OT multiplier  (if enabled)

  bonus         = paid once a year / anniversary / monthly as per HRPolicy

  deductions    = PF (fixed) + ESIC (% of earned gross, within wage limit)
                + PT + per-minute late/early penalty (if enabled)

  net salary    = CTC - attendance deduction + extra pay - deductions
  final payable = net salary + bonus

Staff groups (Location type) - every number below is a Policy Settings value
----------------------------------------------------------------------------
Main office (HO): the formula above, plus
  * late coming AND early going marks: every N = 0.5 day   (default N = 3)
  * optional permissions a month: a late coming / early going within the
    permission length is not a mark                     (default 0 permissions)

Branch / plant (OPS):
  daily hours   = branch: ops_shift_hours (default 8) / plant: plant_shift_hours (default 9)
  credited days = present + worked-off + 0.5 x half days + paid leave
  paid offs     = 1 per ops_days_per_paid_off credited days (default 6), up to
                  ops_paid_offs_per_month (default 4); the last one needs
                  (days in month - paid offs) credited days
  paid days     = credited days + paid offs   (max = days employed)
  LOP days      = days in month - paid days
  missing punch = half day; plant: + factory_missing_punch_hours credited (default 4.5 h)
  overtime hrs  = worked hours + daily hours per paid off / paid leave
                  - (days employed x daily hours)
  OT rate       = CTC / (days in month x daily hours)
  late fine     = ops_late_fine x (late days + early-going days)   (default 0 = off)

Everyone: advance / loan instalments are deducted (never below zero);
bonus = average monthly CTC of the 12 months before the payout month.
"""

import calendar
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from dateutil.relativedelta import relativedelta

TWO = Decimal("0.01")


def money(value):
    return Decimal(value).quantize(TWO, rounding=ROUND_HALF_UP)


class PayrollSummary(dict):
    """dict that also allows attribute access (templates + PDF)."""

    def __getattr__(self, item):
        try:
            return self[item]
        except KeyError as exc:
            raise AttributeError(item) from exc


def format_hours(minutes):
    """2690 -> '44:50' (hours:minutes)."""
    minutes = int(round(minutes or 0))
    return f"{minutes // 60}:{minutes % 60:02d}"


def worked_minutes(record):
    """
    Minutes actually worked on one attendance day.

    * IN and OUT both present -> OUT - IN (overnight shifts supported).
    * Only one punch (missing punch) -> 0, the duration cannot be known.
    * No punches -> the imported/stored duration (e.g. entered by HR).
    """
    from app.services.hr_rules import duration_to_minutes, minutes_between

    has_in = record.in_time is not None
    has_out = record.out_time is not None
    if has_in and has_out:
        if record.in_time == record.out_time:
            return 0
        return minutes_between(record.in_time, record.out_time)
    if has_in or has_out or record.missing_punch:
        return 0
    return duration_to_minutes(record.work_duration)


def _pt_maharashtra(gross, month):
    # Maharashtra PT (men): <=7,500 nil; 7,501-10,000 Rs.175;
    # >10,000 Rs.200 (Rs.300 in February).
    if gross <= 7500:
        return Decimal("0")
    if gross <= 10000:
        return Decimal("175")
    return Decimal("300") if month == 2 else Decimal("200")


def _revisions(employee):
    if not employee.pk:
        return []
    return list(employee.salary_revisions.order_by("effective_from"))


def ctc_on(employee, day, revisions=None):
    """Monthly CTC in force on `day` (from the salary history)."""
    revisions = _revisions(employee) if revisions is None else revisions
    if not revisions:
        return Decimal(employee.ctc_pm or 0)
    current = revisions[0].ctc_pm
    for rev in revisions:
        if rev.effective_from <= day:
            current = rev.ctc_pm
        else:
            break
    return Decimal(current)


def average_ctc(employee, year, month, months=12):
    """
    Average monthly CTC over the `months` months BEFORE (year, month),
    counting only months after joining.

    Joined at 10,000, 12,000 after 6 months -> (6 x 10,000 + 6 x 12,000) / 12
    = 11,000. No increase -> simply the CTC.
    """
    revisions = _revisions(employee)
    if not revisions:
        return Decimal(employee.ctc_pm or 0)

    first = date(year, month, 1) - relativedelta(months=months)
    joined = employee.joining_date.replace(day=1) if employee.joining_date else None
    values = []
    for i in range(months):
        day = first + relativedelta(months=i)
        if joined and day < joined:
            continue
        values.append(ctc_on(employee, day, revisions))
    if not values:
        return Decimal(employee.ctc_pm or 0)
    return sum(values) / len(values)


def bonus_base(employee, year, month, policy):
    """Yearly bonus amount: manual field, else average CTC x months of CTC."""
    yearly = Decimal(employee.yearly_bonus or 0)
    if yearly > 0:
        return yearly
    return average_ctc(employee, year, month) * policy.bonus_months_of_ctc


def _bonus_for_month(employee, year, month, policy):
    from app.models import HRPolicy

    if not employee.joining_date:
        return Decimal("0"), False

    eligible_from = employee.joining_date + relativedelta(
        months=policy.bonus_eligibility_months,
    )
    month_end = date(year, month, calendar.monthrange(year, month)[1])
    eligible = month_end >= eligible_from

    if not eligible:
        return Decimal("0"), False

    mode = policy.bonus_payout
    if mode == HRPolicy.BonusPayout.ANNIVERSARY and month != employee.joining_date.month:
        return Decimal("0"), True
    if mode == HRPolicy.BonusPayout.FIXED_MONTH and month != policy.bonus_payout_month:
        return Decimal("0"), True

    yearly = bonus_base(employee, year, month, policy)

    if mode == HRPolicy.BonusPayout.MONTHLY:
        return money(yearly / 12), True
    return money(yearly), True


def _sandwich_days(records_by_date, month_start, month_end):
    """Weekly off / holiday with an absence on both sides counts as LOP."""
    absent = {"A", "LOP"}
    off = {"WO", "H"}
    count = 0
    for day, rec in records_by_date.items():
        if rec.status not in off:
            continue
        before = day - timedelta(days=1)
        while before in records_by_date and records_by_date[before].status in off:
            before -= timedelta(days=1)
        after = day + timedelta(days=1)
        while after in records_by_date and records_by_date[after].status in off:
            after += timedelta(days=1)
        if (
            before in records_by_date
            and after in records_by_date
            and records_by_date[before].status in absent
            and records_by_date[after].status in absent
        ):
            count += 1
    return count


def ops_offs_thresholds(employed_days, days_in_month, policy):
    """
    Credited days needed for each paid off.
    Full 30-day month -> [7, 14, 21, 26]; 31-day -> [7, 14, 21, 27];
    28-day -> [7, 14, 21, 24]. Part month (joining / exit) -> fewer offs.
    """
    full = policy.ops_paid_offs_per_month
    if employed_days <= 0 or full <= 0:
        return []
    if employed_days >= days_in_month:
        max_offs = full
    else:
        max_offs = int(
            (Decimal(full) * employed_days / days_in_month).to_integral_value(ROUND_HALF_UP)
        )
    if max_offs <= 0:
        return []
    last = max(1, employed_days - max_offs)
    per = max(1, policy.ops_days_per_paid_off)
    return [min(per * k, last) for k in range(1, max_offs)] + [last]


def advance_lines(employee, year, month, available):
    """
    Advance / loan instalments due this month: [(advance, amount)].
    Never more than the outstanding balance or than `available` salary.
    """
    from django.db.models import Sum

    if not employee.pk:
        return []
    month_start = date(year, month, 1)
    lines = []
    available = max(Decimal("0"), Decimal(available))
    advances = employee.advances.filter(
        is_active=True, recover_from__lte=month_start,
    ).order_by("given_on", "id")
    for adv in advances:
        recovered_elsewhere = (
            adv.recoveries.exclude(year=year, month=month)
            .aggregate(t=Sum("amount"))["t"] or Decimal("0")
        )
        outstanding = adv.amount - recovered_elsewhere
        if outstanding <= 0:
            continue
        due = money(min(adv.installment, outstanding, available))
        if due <= 0:
            continue
        lines.append((adv, due))
        available -= due
    return lines


def calculate_payroll(employee, year, month, policy=None):
    from app.models import Attendance, HRPolicy, LeaveRequest, Payroll

    policy = policy or HRPolicy.get_solo()

    days_in_month = calendar.monthrange(year, month)[1]
    month_start = date(year, month, 1)
    month_end = date(year, month, days_in_month)

    if policy.salary_days_basis == HRPolicy.SalaryDaysBasis.CALENDAR:
        salary_days = Decimal(days_in_month)
    else:
        salary_days = Decimal(policy.fixed_salary_days)

    ctc = Decimal(employee.ctc_pm or 0)
    per_day = (ctc / salary_days) if salary_days else Decimal("0")

    # ---- employment window inside this month ----
    work_start = max(month_start, employee.joining_date or month_start)
    work_end = month_end
    if employee.exit_date:
        work_end = min(work_end, employee.exit_date)

    if work_start > work_end:
        not_employed_days = days_in_month
    else:
        not_employed_days = (work_start - month_start).days + (month_end - work_end).days

    all_records = Attendance.objects.filter(
        employee=employee,
        attendance_date__range=[month_start, month_end],
    ).order_by("attendance_date")

    records = [
        r for r in all_records
        if work_start <= r.attendance_date <= work_end
    ]
    by_date = {r.attendance_date: r for r in records}

    def count(status):
        return sum(1 for r in records if r.status == status)

    present_days = count("P")
    absent_days = count("A")
    half_days = count("HD")
    lop_marked_days = count("LOP")
    paid_leave_days = count("L")
    weekly_off_days = count("WO")
    holiday_days = count("H")
    off_worked_days = count("WOP")
    missing_punch_days = sum(1 for r in records if r.missing_punch)
    late_marks = sum(1 for r in records if r.is_late_mark)
    early_marks = sum(1 for r in records if r.is_early_mark)
    # Early going follows the same rule as late coming.
    marks_total = late_marks + early_marks
    late_minutes_total = sum(r.late_minutes for r in records)
    early_minutes_total = sum(r.early_leave_minutes for r in records)

    day_minutes = {r.pk: worked_minutes(r) for r in all_records}
    work_minutes = sum(day_minutes[r.pk] for r in records)
    worked_days = sum(1 for r in records if day_minutes[r.pk] > 0)
    avg_minutes = work_minutes / worked_days if worked_days else 0
    month_attendance = [
        {"record": r, "minutes": day_minutes[r.pk], "hours": format_hours(day_minutes[r.pk])}
        for r in records
    ]
    overtime_minutes = sum(
        int(r.overtime_duration.total_seconds() // 60)
        for r in records if r.overtime_duration
    )

    group = employee.staff_group
    rule = employee.shift_rule
    ops = group == "OPS"
    # Branch / plant staff with no attendance at all this month (not on
    # biometric yet): paid like before (no cut) and flagged on the payroll page.
    no_attendance = ops and not records and work_start <= work_end
    ops_days = ops and not no_attendance

    employed_days = 0
    if work_start <= work_end:
        employed_days = (work_end - work_start).days + 1

    late_penalty_days = Decimal("0")
    permissions_used = 0
    effective_late_marks = marks_total
    sandwich_days = 0
    unmarked_days = 0
    earned_offs = 0
    offs_thresholds = []
    credited_days = Decimal("0")
    credited_hours = Decimal("0")
    ot_threshold_hours = Decimal("0")
    ot_hourly_rate = Decimal("0")
    late_fine_per_day = Decimal("0")
    missing_punch_hours = Decimal("0")

    if ops_days:
        # ---- Branch / plant: paid offs earned by days worked ----
        salary_days = Decimal(days_in_month)
        per_day = (ctc / salary_days) if salary_days else Decimal("0")

        credited_days = (
            Decimal(present_days + off_worked_days + paid_leave_days)
            + Decimal("0.5") * half_days
        )
        offs_thresholds = ops_offs_thresholds(employed_days, days_in_month, policy)
        earned_offs = sum(1 for t in offs_thresholds if credited_days >= t)

        paid_days = min(Decimal(employed_days), credited_days + earned_offs)
        lop_days = salary_days - paid_days

        is_plant = bool(employee.location and employee.location.location_type == "FACTORY")
        shift_hours = Decimal(
            (policy.plant_shift_hours if is_plant else policy.ops_shift_hours) or 8
        )
        # Missing punch = half day; worked time is unknown, so plant staff
        # get a fixed number of hours (Policy Settings, default 4.5 h) for that day.
        if is_plant:
            missing_punch_hours = Decimal(policy.factory_missing_punch_hours or 0) * sum(
                1 for r in records if r.missing_punch and r.status in {"HD", "P", "WOP"}
            )
        credited_hours = (
            Decimal(work_minutes) / 60
            + missing_punch_hours
            + Decimal(earned_offs + paid_leave_days) * shift_hours
        )
        ot_threshold_hours = Decimal(employed_days) * shift_hours
        ot_hourly_rate = ctc / (Decimal(days_in_month) * shift_hours)
        ot_hours = max(Decimal("0"), credited_hours - ot_threshold_hours)
        overtime_minutes = int((ot_hours * 60).to_integral_value(ROUND_HALF_UP))

        late_fine_per_day = Decimal(policy.ops_late_fine or 0)
    else:
        # ---- Main office / general rules ----
        # Pro-rata for joining / exit inside the month (scaled to salary days).
        not_employed_lop = (
            Decimal(not_employed_days) * salary_days / Decimal(days_in_month)
        )

        if group == "HO" and policy.office_permissions_per_month:
            # One permission = one late coming OR early going within the limit.
            events = []
            for r in records:
                if r.is_late_mark:
                    events.append((r.attendance_date, 0, r.late_minutes))
                if r.is_early_mark:
                    events.append((r.attendance_date, 1, r.early_leave_minutes))
            for _, _, minutes in sorted(events):
                if permissions_used >= policy.office_permissions_per_month:
                    break
                if minutes <= policy.office_permission_minutes:
                    permissions_used += 1
        effective_late_marks = marks_total - permissions_used

        if policy.late_marks_per_half_day and not ops:
            late_penalty_days = Decimal("0.5") * (
                effective_late_marks // policy.late_marks_per_half_day
            )

        if policy.sandwich_rule and not ops:
            sandwich_days = _sandwich_days(by_date, month_start, month_end)

        if work_start <= work_end:
            unmarked_days = max(0, employed_days - len(records))

        lop_days = (
            Decimal(absent_days)
            + Decimal("0.5") * half_days
            + Decimal(lop_marked_days)
            + late_penalty_days
            + Decimal(sandwich_days)
            + not_employed_lop
            + (Decimal(unmarked_days) if policy.unmarked_days_as_absent and not ops else 0)
        )
        if no_attendance:
            lop_days = not_employed_lop
        paid_days = max(Decimal("0"), salary_days - lop_days)

    attendance_deduction = min(ctc, money(lop_days * per_day))
    earned_basic = ctc - attendance_deduction

    # ---- extra earnings ----
    extra_days = sum((r.extra_day_credit for r in records), Decimal("0"))
    off_work_pay = Decimal("0")
    if not ops and policy.weekly_off_work == HRPolicy.WeeklyOffWork.EXTRA_DAY:
        off_work_pay = money(extra_days * per_day)

    overtime_pay = Decimal("0")
    if ops_days:
        if policy.ops_overtime and overtime_minutes:
            overtime_pay = money(Decimal(overtime_minutes) / 60 * ot_hourly_rate)
    else:
        pay_ot = policy.pay_overtime or policy.weekly_off_work == HRPolicy.WeeklyOffWork.OVERTIME
        if pay_ot and rule and overtime_minutes and not ops:
            hourly = per_day / Decimal(rule.required_hours or 8)
            overtime_pay = money(
                Decimal(overtime_minutes) / 60 * hourly * Decimal(rule.overtime_rate_multiplier or 1)
            )
        if ops:
            overtime_minutes = 0

    other_earnings = off_work_pay + overtime_pay
    earned_gross = earned_basic + other_earnings

    # ---- deductions ----
    pf = money(employee.is_pf or 0) if earned_basic > 0 else Decimal("0")

    esic_percent = Decimal(employee.is_esic or 0)
    esic = Decimal("0")
    if esic_percent > 0 and (
        not policy.esic_wage_limit or ctc <= policy.esic_wage_limit
    ):
        esic = money(earned_gross * esic_percent / 100)

    if policy.pt_mode == HRPolicy.PTMode.MAHARASHTRA:
        pt = _pt_maharashtra(earned_gross, month)
    else:
        pt = Decimal(employee.is_pt or 0)
        if pt > 0 and month == 2:
            pt = Decimal(policy.pt_february_amount)
    if earned_gross <= 0:
        pt = Decimal("0")
    pt = money(pt)

    late_penalty_amount = Decimal("0")
    if policy.per_minute_late_deduction and rule and not ops:
        if rule.late_deduction_enabled:
            late_penalty_amount += Decimal(late_minutes_total) * rule.late_deduction_per_minute
        if rule.early_deduction_enabled:
            late_penalty_amount += Decimal(early_minutes_total) * rule.early_deduction_per_minute
        late_penalty_amount = money(late_penalty_amount)

    late_fine = money(late_fine_per_day * marks_total) if ops else Decimal("0")
    # A fine can never take the salary below zero.
    late_fine = min(late_fine, max(Decimal("0"), earned_gross - pf - esic - pt - late_penalty_amount))

    statutory = pf + esic + pt + late_penalty_amount + late_fine

    available = earned_gross - statutory
    advances_due = advance_lines(employee, year, month, available)
    advance_deduction = sum((amount for _, amount in advances_due), Decimal("0"))

    total_deductions = attendance_deduction + statutory + advance_deduction

    net_salary = max(Decimal("0"), ctc + other_earnings - total_deductions)

    bonus_amount, bonus_eligible = _bonus_for_month(employee, year, month, policy)
    final_payable = net_salary + bonus_amount

    def f(value):
        return float(money(value))

    return PayrollSummary(
        year=year,
        month=month,
        month_name=calendar.month_name[month],
        days_in_month=days_in_month,
        salary_days=f(salary_days),
        attendance_count=len(records),
        total_monthly_hours=round(work_minutes / 60, 2),
        total_work_minutes=work_minutes,
        total_hours_display=format_hours(work_minutes),
        worked_days=worked_days,
        avg_hours_display=format_hours(avg_minutes),
        overtime_hours=round(overtime_minutes / 60, 2),
        overtime_hours_display=format_hours(overtime_minutes),
        # kept the old name used by templates; now = days actually paid
        full_days=f(paid_days),
        paid_days=f(paid_days),
        monthly_salary=f(ctc),
        daily_rate=f(per_day),
        earned_basic=f(earned_basic),
        present_days=present_days,
        full_day_absent_days=absent_days,
        half_day_absent_days=half_days,
        lop_mark_days=lop_marked_days,
        paid_leave_days=paid_leave_days,
        weekly_off_days=weekly_off_days,
        holiday_days=holiday_days,
        off_worked_days=off_worked_days,
        extra_days=f(extra_days),
        missing_punch_days=missing_punch_days,
        late_marks=late_marks,
        early_marks=early_marks,
        marks_total=marks_total,
        late_penalty_days=f(late_penalty_days),
        sandwich_days=sandwich_days,
        not_employed_days=not_employed_days,
        unmarked_days=unmarked_days,
        lop_days=f(lop_days),
        attendance_deduction=f(attendance_deduction),
        off_work_pay=f(off_work_pay),
        overtime_pay=f(overtime_pay),
        other_earnings=f(other_earnings),
        pf_deduction=f(pf),
        esic_percent=float(esic_percent),
        esic_deduction=f(esic),
        pt_deduction=f(pt),
        late_penalty_amount=f(late_penalty_amount),
        statutory_deductions=f(statutory),
        total_deductions=f(total_deductions),
        total_earnings=f(ctc + other_earnings + bonus_amount),
        net_salary=f(net_salary),
        bonus_amount=f(bonus_amount),
        bonus_eligible=bonus_eligible,
        bonus_status="Eligible" if bonus_eligible else "Not Eligible",
        final_payable=f(final_payable),
        staff_group=group,
        staff_group_label={"HO": "Main office", "OPS": "Branch / plant"}.get(group, "General"),
        no_attendance=no_attendance,
        employed_days=employed_days,
        credited_days=f(credited_days),
        earned_offs=earned_offs,
        offs_thresholds=offs_thresholds,
        max_paid_offs=len(offs_thresholds),
        credited_hours=f(credited_hours),
        ot_threshold_hours=f(ot_threshold_hours),
        ot_hourly_rate=f(ot_hourly_rate),
        late_fine=f(late_fine),
        late_fine_per_day=f(late_fine_per_day),
        missing_punch_hours=f(missing_punch_hours),
        permissions_used=permissions_used,
        effective_late_marks=effective_late_marks,
        advance_deduction=f(advance_deduction),
        advance_lines=[
            {"advance": adv, "amount": float(amount), "label": adv.get_kind_display()}
            for adv, amount in advances_due
        ],
        employment_type=employee.employment_type,
        is_off_roll=employee.is_off_roll,
        recent_attendance=all_records[:10],
        month_attendance=month_attendance,
        recent_leaves=LeaveRequest.objects.filter(employee=employee).order_by("-start_date")[:5],
        recent_payrolls=Payroll.objects.filter(employee=employee).order_by("-year", "-month", "-id")[:5],
    )


def save_payroll(employee, year, month, policy=None):
    """
    Create / refresh the stored Payroll row for one employee-month.
    PAID payrolls are locked and never recalculated.
    Returns (payroll, action) where action is created/updated/locked/skipped.
    """
    from app.models import Payroll

    existing = Payroll.objects.filter(employee=employee, year=year, month=month).first()
    if existing and existing.status == Payroll.Status.PAID:
        return existing, "locked"

    if employee.joining_date and date(year, month, 1) < employee.joining_date.replace(day=1):
        return None, "skipped"

    s = calculate_payroll(employee, year, month, policy=policy)

    payroll = existing or Payroll(employee=employee, year=year, month=month)
    payroll.monthly_ctc = Decimal(str(s.monthly_salary))
    payroll.salary_days = Decimal(str(s.salary_days))
    payroll.paid_days = Decimal(str(s.paid_days))
    payroll.lop_days = Decimal(str(s.lop_days))
    payroll.extra_days = Decimal(str(s.extra_days))
    payroll.late_marks = s.late_marks
    payroll.early_marks = s.early_marks
    payroll.attendance_deduction = Decimal(str(s.attendance_deduction))
    payroll.basic_salary = Decimal(str(s.earned_basic))
    payroll.other_earnings = Decimal(str(s.other_earnings))
    payroll.bonus_amount = Decimal(str(s.bonus_amount))
    payroll.pf_deduction = Decimal(str(s.pf_deduction))
    payroll.esic_deduction = Decimal(str(s.esic_deduction))
    payroll.pt_deduction = Decimal(str(s.pt_deduction))
    payroll.earned_offs = Decimal(str(s.earned_offs))
    payroll.overtime_hours = Decimal(str(s.overtime_hours))
    payroll.overtime_pay = Decimal(str(s.overtime_pay))
    payroll.late_fine = Decimal(str(s.late_fine))
    payroll.advance_deduction = Decimal(str(s.advance_deduction))

    statutory = Decimal(str(s.statutory_deductions)) + payroll.advance_deduction
    # Deductions can never push net below zero.
    max_deduction = payroll.basic_salary + payroll.other_earnings + payroll.bonus_amount
    payroll.deduction_amount = min(statutory, max_deduction)
    payroll.status = Payroll.Status.GENERATED
    payroll.save()

    _record_advance_recoveries(employee, year, month, s.advance_lines)

    return payroll, ("updated" if existing else "created")


def _record_advance_recoveries(employee, year, month, lines):
    """Store this month's advance / loan instalments (replaces earlier run)."""
    from app.models import AdvanceRecovery

    keep = []
    for line in lines:
        rec, _ = AdvanceRecovery.objects.update_or_create(
            advance=line["advance"], year=year, month=month,
            defaults={"amount": Decimal(str(line["amount"]))},
        )
        keep.append(rec.pk)
    AdvanceRecovery.objects.filter(
        advance__employee=employee, year=year, month=month,
    ).exclude(pk__in=keep).delete()
