"""
Attendance rules engine.

ONE place decides what a day's attendance means. It is used by:
  * the biometric attendance import,
  * `python manage.py recalculate_attendance`,
  * the "Apply rules to existing attendance" button on the Policy Settings page,
  * HR's manual attendance correction screen.

All thresholds come from HRPolicy (company-wide) and ShiftRule
(per shift), so changing a rule never needs a code change.

Day evaluation order
--------------------
1. Approved leave on the date and no punches  -> L (paid) / LOP (unpaid)
2. Company holiday or device status "H"       -> H   (WOP if punched in)
3. Weekly off (device WO/WOP, special off date,
   or the shift's fixed weekly-off day)       -> WO  (WOP if worked)
3a. Approved work from home (head office only)
    Policy Settings "WFH attendance" = Login / logout (default):
      portal login / logout times are treated like office punches
      (merged with any biometric punches: earliest IN, latest OUT)
      and judged by the normal office rules        -> P / HD / A, WFH
      no login at all                               -> A, flagged for HR
    Policy Settings "WFH attendance" = Approval only:
      no punches                                    -> P (full) / HD (half), WFH
      half-day WFH + one half worked in office      -> P, WFH
4. Device says HD                             -> HD
5. Both punches                               -> P / HD / A by worked hours
6. Only one punch                             -> HR Policy missing-punch action
7. No punches                                 -> A

Branch / plant staff (Location type Outlet or Factory)
  * no fixed weekly off; device WO = rotational off (unpaid by itself -
    paid offs are earned by days worked, see services/payroll.py)
  * company holidays are working days (unless Policy Settings says otherwise)
  * working on an off day = normal day (extra time -> monthly overtime)
  * late = IN after shift start + 15 min grace; shift = roster, else the
    nearest outlet shift (Opening / Middle / Closing); factory = 24 h, no late marks.
  * factory: IN today + OUT tomorrow = one day (see pair_factory_punches)
"""

from datetime import datetime, timedelta, time
from decimal import Decimal

from django.db.models import Q

# ---------------------------------------------------------------------
# Generic parsers / helpers
# ---------------------------------------------------------------------

DEVICE_STATUS_ALIASES = {
    "P": "P",
    "PR": "P",
    "PRESENT": "P",
    "A": "A",
    "AB": "A",
    "ABSENT": "A",
    "WO": "WO",
    "W": "WO",
    "WOP": "WOP",
    "WO-P": "WOP",
    "WOH": "WOP",
    "H": "H",
    "HO": "H",
    "HP": "WOP",
    "L": "L",
    "HD": "HD",
    "1/2P": "HD",
    "P/2": "HD",
    "½P": "HD",
}


def normalise_device_status(value):
    value = (value or "").strip().upper()
    return DEVICE_STATUS_ALIASES.get(value, value)


def time_to_minutes(value):
    if value is None:
        return None
    return value.hour * 60 + value.minute


def minutes_between(start_time, end_time):
    """Minutes from start to end, supporting overnight shifts."""
    if not start_time or not end_time:
        return 0
    start = time_to_minutes(start_time)
    end = time_to_minutes(end_time)
    if end < start:
        end += 24 * 60
    return max(0, end - start)


def duration_to_minutes(value):
    if not value:
        return 0
    if isinstance(value, timedelta):
        return int(value.total_seconds() // 60)
    return 0


def parse_duration_text(value):
    """'8:27' / '08:27:00' / time / timedelta -> timedelta."""
    if value is None:
        return timedelta(0)
    if isinstance(value, timedelta):
        return value
    if isinstance(value, (time, datetime)):
        return timedelta(hours=value.hour, minutes=value.minute, seconds=value.second)

    value = str(value).strip()
    if not value:
        return timedelta(0)

    try:
        parts = value.split(":")
        if len(parts) == 2:
            return timedelta(hours=int(parts[0]), minutes=int(parts[1]))
        if len(parts) == 3:
            return timedelta(
                hours=int(parts[0]),
                minutes=int(parts[1]),
                seconds=int(float(parts[2])),
            )
    except (ValueError, TypeError):
        pass
    return timedelta(0)


def parse_time_text(value):
    if value is None:
        return None
    if isinstance(value, time):
        return value
    if isinstance(value, datetime):
        return value.time()

    value = str(value).strip()
    if not value:
        return None

    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M:%S %p"):
        try:
            return datetime.strptime(value, fmt).time()
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------
# Calendar lookups
# ---------------------------------------------------------------------

def office_hours(employee):
    """(start, end) of the head office from Locations & shop timings, or None."""
    loc = employee.location
    if loc is not None and loc.location_type == "HO" and loc.opening_time and loc.closing_time:
        return loc.opening_time, loc.closing_time
    return None


def is_fixed_weekly_off(employee, attendance_date, policy=None):
    """Special off date for the employee, else the fixed weekly off day
    (head office: Policy Settings; others: the shift rule)."""
    if employee.weekly_off_dates.filter(off_date=attendance_date).exists():
        return True

    if policy is not None and employee.staff_group == "HO":
        return attendance_date.weekday() == policy.office_weekly_off_day

    rule = employee.shift_rule
    if not rule or not rule.weekly_off_is_fixed:
        return False
    return attendance_date.weekday() == rule.weekly_off_day


def get_holiday(employee, attendance_date):
    from app.models import Holiday

    return (
        Holiday.objects.filter(holiday_date=attendance_date)
        .filter(Q(location__isnull=True) | Q(location_id=employee.location_id))
        .first()
    )


def get_approved_leave(employee, attendance_date):
    from app.models import LeaveRequest

    return (
        LeaveRequest.objects.filter(
            employee=employee,
            status=LeaveRequest.Status.APPROVED,
            start_date__lte=attendance_date,
            end_date__gte=attendance_date,
        )
        .order_by("-id")
        .first()
    )


def get_approved_wfh(employee, attendance_date):
    """Approved work-from-home request covering the date (head office staff only)."""
    from app.models import WorkFromHome

    if not employee.pk or employee.staff_group != "HO":
        return None
    return (
        WorkFromHome.objects.filter(
            employee=employee,
            status=WorkFromHome.Status.APPROVED,
            start_date__lte=attendance_date,
            end_date__gte=attendance_date,
        )
        .order_by("-id")
        .first()
    )


def get_wfh_log(employee, attendance_date):
    """Portal login / logout record of the day, if any."""
    from app.models import WFHDayLog

    if not employee.pk:
        return None
    return WFHDayLog.objects.filter(employee=employee, work_date=attendance_date).first()


def _earliest(a, b):
    return min(t for t in (a, b) if t is not None) if (a or b) else None


def _latest(a, b):
    return max(t for t in (a, b) if t is not None) if (a or b) else None


# ---------------------------------------------------------------------
# Shifts: roster, outlet shop shifts
# ---------------------------------------------------------------------

def get_rostered_shift(employee, attendance_date):
    """Shift from the roster (ShiftAssignment) covering this date, if any."""
    if not employee.pk or attendance_date is None:
        return None
    assignment = (
        employee.shift_assignments.filter(start_date__lte=attendance_date)
        .filter(Q(end_date__isnull=True) | Q(end_date__gte=attendance_date))
        .select_related("shift_rule")
        .order_by("-start_date", "-id")
        .first()
    )
    return assignment.shift_rule if assignment else None


def _shift_time(value, add_minutes):
    total = (value.hour * 60 + value.minute + add_minutes) % (24 * 60)
    return time(total // 60, total % 60)


def shop_shifts(location, policy):
    """
    Outlet shifts: [(label, start, end, grace_minutes, flexible)].

    The Shift rules linked to the outlet ("Used at outlets" - Django Admin ->
    Shift rules). If an outlet has none linked yet, the automatic shifts
    from its opening / closing time are used:
      Opening = opening + shift hours, Middle = Policy Settings middle shift,
      Closing = closing - shift hours -> closing.
    Factory: only the Shift rules linked to it (e.g. Day / Night). With none
    linked, the factory has no fixed shift and late is not measured.
    """
    if location is None or location.location_type not in {"OUTLET", "FACTORY"} or not location.pk:
        return []

    rules = list(location.outlet_shift_rules.filter(is_active=True).order_by("shift_start"))
    if rules:
        shifts = [
            (r.name, r.shift_start, r.shift_end, r.concession_minutes, r.is_flexible)
            for r in rules
        ]
    elif location.location_type == "FACTORY":
        return []
    else:
        from app.services.outlet_shifts import KINDS, automatic_times

        shifts = [
            (KINDS[kind], start, end, policy.ops_grace_minutes, False)
            for kind, (start, end) in automatic_times(location, policy).items()
        ]
        if not (location.opening_time or location.closing_time):
            shifts = []

    unique, seen = [], set()
    for shift in shifts:
        if shift[1] not in seen:  # same start twice -> keep one
            seen.add(shift[1])
            unique.append(shift)
    return unique


def _signed_minutes(from_time, to_time):
    """to - from in minutes, wrapped to -720..+720 (handles midnight)."""
    diff = time_to_minutes(to_time) - time_to_minutes(from_time)
    if diff > 720:
        diff -= 1440
    elif diff < -720:
        diff += 1440
    return diff


def resolve_ops_shift(employee, attendance_date, in_time, policy):
    """
    Shift used to judge late coming for branch / plant staff.
    Returns (label, start, end, flexible, grace_minutes) or None (= late not measured).

    1. Roster (ShiftAssignment) for that date.
    2. Branch / plant: the linked shift rule whose start is nearest to the IN punch.
       Factory with no shift rule linked: late not measured.
    """
    rule = get_rostered_shift(employee, attendance_date)
    if rule is not None:
        return rule.name, rule.shift_start, rule.shift_end, rule.is_flexible, rule.concession_minutes

    options = shop_shifts(employee.location, policy)
    if options and in_time is not None:
        label, start, end, grace, flexible = min(
            options, key=lambda opt: abs(_signed_minutes(opt[1], in_time))
        )
        if not any(ch.isdigit() for ch in label):
            label = f"{label} {start:%H:%M}-{end:%H:%M}"
        return label, start, end, flexible, grace
    return None


def calculate_ops_late(employee, attendance_date, in_time, out_time, policy):
    """
    Branch / plant: returns
    (late_minutes, is_late_mark, early_minutes, shift label, is_early_mark).
    Early going uses the same grace as late coming.
    """
    shift = resolve_ops_shift(employee, attendance_date, in_time, policy)
    if shift is None:
        return 0, False, 0, "", False
    label, start, end, flexible, grace = shift
    if flexible or in_time is None:
        return 0, False, 0, label, False

    late, is_late = 0, False
    raw_late = _signed_minutes(start, in_time)
    if raw_late > grace:
        is_late = True
        late = raw_late if policy.late_minutes_from_shift_start else raw_late - grace

    early = 0
    if out_time is not None:
        early = max(0, _signed_minutes(out_time, end))
    return late, is_late, early, label, early > grace


# ---------------------------------------------------------------------
# Late / early / overtime
# ---------------------------------------------------------------------

def calculate_late(employee, in_time, policy, rule=None):
    """Returns (late_minutes, is_late_mark)."""
    rule = rule or employee.shift_rule
    if not rule or not in_time or rule.is_flexible:
        return 0, False

    raw_late = time_to_minutes(in_time) - time_to_minutes(rule.shift_start)
    if raw_late <= rule.concession_minutes:
        return 0, False

    if policy.late_minutes_from_shift_start:
        return raw_late, True
    return raw_late - rule.concession_minutes, True


def calculate_early_leave(employee, out_time, rule=None):
    rule = rule or employee.shift_rule
    if not rule or not out_time or rule.is_flexible:
        return 0

    shift_end = time_to_minutes(rule.shift_end)
    shift_start = time_to_minutes(rule.shift_start)
    out_minutes = time_to_minutes(out_time)

    # Overnight shift: shift end is "tomorrow".
    if shift_end < shift_start:
        shift_end += 24 * 60
        if out_minutes < shift_start:
            out_minutes += 24 * 60

    return max(0, shift_end - out_minutes)


def calculate_daily_overtime(employee, work_duration, rule=None):
    rule = rule or employee.shift_rule
    if not rule or rule.overtime_type not in {"DAILY", "BOTH"}:
        return timedelta(0)

    required = int(float(rule.required_hours) * 60)
    overtime = (
        duration_to_minutes(work_duration)
        - required
        - rule.daily_overtime_after_minutes
    )
    if overtime <= 0:
        return timedelta(0)

    if rule.maximum_overtime_minutes_per_day:
        overtime = min(overtime, rule.maximum_overtime_minutes_per_day)
    return timedelta(minutes=overtime)


def calculate_weekly_overtime(employee, week_start):
    """Weekly OT for the 7 days starting week_start (for shift rules with WEEKLY/BOTH)."""
    rule = employee.shift_rule
    if not rule or rule.overtime_type not in {"WEEKLY", "BOTH"}:
        return timedelta(0)

    week_end = week_start + timedelta(days=6)
    records = employee.attendance_records.filter(
        attendance_date__range=[week_start, week_end],
        status__in=["P", "HD", "WOP"],
    )
    total = sum(duration_to_minutes(r.work_duration) for r in records)
    overtime = total - rule.weekly_overtime_after_minutes
    if overtime <= 0:
        return timedelta(0)
    if rule.maximum_overtime_minutes_per_week:
        overtime = min(overtime, rule.maximum_overtime_minutes_per_week)
    return timedelta(minutes=overtime)


# ---------------------------------------------------------------------
# The day evaluator
# ---------------------------------------------------------------------

def _hours(minutes):
    return Decimal(minutes) / Decimal(60)


def classify_by_hours(work_minutes, policy):
    hours = _hours(work_minutes)
    if policy.absent_below_hours and hours < policy.absent_below_hours:
        return "A"
    if policy.half_day_below_hours and hours < policy.half_day_below_hours:
        return "HD"
    return "P"


def off_day_credit(work_minutes, missing_punch, policy):
    """Credit (in days) for working on a weekly off / holiday."""
    if missing_punch:
        return Decimal("0.5")
    if work_minutes <= 0:
        return Decimal("0")
    if policy.half_day_below_hours and _hours(work_minutes) < policy.half_day_below_hours:
        return Decimal("0.5")
    return Decimal("1.0")


def office_split_time(start, end, policy):
    """Half-day split: the Policy Settings time, or the middle of the office day."""
    if policy.office_half_day_split:
        return policy.office_half_day_split
    start_min = start.hour * 60 + start.minute
    end_min = end.hour * 60 + end.minute
    if end_min <= start_min:
        end_min += 24 * 60
    middle = (start_min + (end_min - start_min) // 2) % (24 * 60)
    return time(middle // 60, middle % 60)


def office_session_day(start, end, in_time, out_time, policy):
    """
    Main office day with both punches, judged by the two half-day sessions
    (office start -> split time, split time -> office end).

      * IN after the split time or OUT before it (no grace)
            -> less than a half session: Absent, flagged for HR to review
      * late AND early by more than the limit -> neither half complete: same
      * late OR early by more than the limit (default 120 min)
            -> Half Day, no late / early mark
      * otherwise -> Present, with the normal grace-based late / early marks
    """
    split = office_split_time(start, end, policy)
    limit = policy.office_half_day_after_minutes
    grace = policy.office_grace_minutes

    late = _signed_minutes(start, in_time)    # + = came late
    early = _signed_minutes(out_time, end)    # + = left early
    label = f"Office {start:%H:%M}-{end:%H:%M}"

    result = {
        "status": "P",
        "late_minutes": 0,
        "is_late_mark": False,
        "early_leave_minutes": 0,
        "is_early_mark": False,
        "needs_review": False,
        "applied_shift": label,
    }

    short = _signed_minutes(split, in_time) > 0 or _signed_minutes(out_time, split) > 0
    big_late = late > limit
    big_early = early > limit

    if short or (big_late and big_early):
        result.update(status="A", needs_review=True, applied_shift=f"{label} short day")
    elif big_late:
        result.update(status="HD", applied_shift=f"{label} 2nd half")
    elif big_early:
        result.update(status="HD", applied_shift=f"{label} 1st half")
    else:
        if late > grace:
            result["is_late_mark"] = True
            result["late_minutes"] = late if policy.late_minutes_from_shift_start else late - grace
        result["early_leave_minutes"] = max(0, early)
        result["is_early_mark"] = early > grace
    return result


def evaluate_day(
    employee,
    attendance_date,
    device_status="",
    in_time=None,
    out_time=None,
    imported_duration=None,
    policy=None,
):
    """
    Apply every HR rule to one employee-day.

    Returns a dict with the Attendance field values to store.
    """
    from app.models import HRPolicy

    policy = policy or HRPolicy.get_solo()
    device_status = normalise_device_status(device_status)

    has_in = in_time is not None
    has_out = out_time is not None
    missing_punch = has_in != has_out

    # Same IN and OUT (single tap captured twice) is also a missing punch.
    if has_in and has_out and in_time == out_time:
        missing_punch = True
        out_time = None
        has_out = False

    # Biometric punches are what gets stored in in_time / out_time.
    bio_in, bio_out = in_time, out_time

    # Branch / plant staff: rotational offs (earned by days worked, see
    # payroll), no fixed weekly off, and they work on company holidays.
    ops = employee.staff_group == "OPS"

    # Work from home (head office only): portal login / logout times.
    wfh = None if ops else get_approved_wfh(employee, attendance_date)
    wfh_log = get_wfh_log(employee, attendance_date) if wfh is not None else None
    wfh_login_mode = policy.wfh_attendance_mode == HRPolicy.WFHAttendanceMode.LOGIN
    used_wfh_times = False
    if wfh_log is not None and wfh_login_mode:
        # Judge the day on home + office time together: earliest IN, latest OUT.
        in_time = _earliest(in_time, wfh_log.login_time)
        out_time = _latest(out_time, wfh_log.logout_time)
        used_wfh_times = True
        has_in = in_time is not None
        has_out = out_time is not None
        missing_punch = has_in != has_out
        if has_in and has_out and in_time == out_time:
            missing_punch = True
            out_time = None
            has_out = False

    if has_in and has_out:
        work_minutes = minutes_between(in_time, out_time)
    elif imported_duration and not missing_punch and not used_wfh_times:
        work_minutes = duration_to_minutes(imported_duration)
    else:
        work_minutes = 0

    worked = has_in or has_out or work_minutes > 0

    if ops:
        weekly_off = device_status in {"WO", "WOP"} or (
            employee.pk is not None
            and employee.weekly_off_dates.filter(off_date=attendance_date).exists()
        )
        holiday = policy.ops_holidays_off and (
            device_status == "H" or get_holiday(employee, attendance_date) is not None
        )
    else:
        # Where the device reports a weekly off, trust it; otherwise use the
        # employee's fixed / special weekly off.
        if policy.trust_device_weekly_off and device_status in {"WO", "WOP"}:
            weekly_off = True
        elif policy.trust_device_weekly_off and device_status:
            weekly_off = False
        else:
            weekly_off = is_fixed_weekly_off(employee, attendance_date, policy)

        holiday = device_status == "H" or get_holiday(employee, attendance_date) is not None

    leave = get_approved_leave(employee, attendance_date)

    status = None
    extra_credit = Decimal("0")
    work_from_home = False
    wfh_no_login = False

    if leave is not None and not worked:
        status = "L" if leave.is_paid else "LOP"

    elif (holiday or weekly_off) and worked and ops:
        # Working on a rotational off is a normal working day for outlet /
        # factory staff - the extra time is paid as monthly overtime.
        if has_in and has_out:
            status = classify_by_hours(work_minutes, policy)
        elif missing_punch:
            status = policy.missing_punch_action
        else:
            status = classify_by_hours(work_minutes, policy)

    elif holiday or weekly_off:
        if worked:
            status = "WOP"
            extra_credit = off_day_credit(work_minutes, missing_punch, policy)
        else:
            status = "H" if holiday else "WO"

    elif wfh is not None and not worked:
        if wfh_login_mode:
            # Approved work from home but never logged in from the portal.
            status = "A"
            wfh_no_login = True
        else:
            # Approval only: the approved day counts without a login.
            status = "P" if wfh.is_full_day else "HD"
            work_from_home = True

    elif device_status == "HD":
        status = "HD"

    elif has_in and has_out:
        status = classify_by_hours(work_minutes, policy)

    elif missing_punch:
        status = policy.missing_punch_action

    elif device_status == "P" and work_minutes > 0:
        status = classify_by_hours(work_minutes, policy)

    elif device_status == "L":
        status = "L"

    else:
        status = "A"

    late_minutes, is_late_mark = 0, False
    early_minutes, is_early_mark = 0, False
    overtime = timedelta(0)
    applied_shift = ""
    needs_review = False

    if ops:
        # Overtime for branch / plant staff is worked out on monthly hours
        # in payroll, not per day.
        if status in {"P", "HD"}:
            late_minutes, is_late_mark, early_minutes, applied_shift, is_early_mark = calculate_ops_late(
                employee, attendance_date, in_time, out_time, policy,
            )
    elif office_hours(employee) and not get_rostered_shift(employee, attendance_date):
        # Main office: office start / end time from Locations & shop timings,
        # grace from Policy Settings.
        start, end = office_hours(employee)
        applied_shift = f"Office {start:%H:%M}-{end:%H:%M}"
        use_sessions = bool(
            status in {"P", "HD"} and has_in and has_out
            and policy.office_half_day_after_minutes
        )
        if use_sessions:
            # Half-day sessions: office start -> split, split -> office end.
            day = office_session_day(start, end, in_time, out_time, policy)
            status = day["status"]
            late_minutes, is_late_mark = day["late_minutes"], day["is_late_mark"]
            early_minutes, is_early_mark = day["early_leave_minutes"], day["is_early_mark"]
            needs_review = day["needs_review"]
            applied_shift = day["applied_shift"]
        elif status in {"P", "HD"} and in_time is not None:
            raw_late = _signed_minutes(start, in_time)
            if raw_late > policy.office_grace_minutes:
                is_late_mark = True
                late_minutes = (
                    raw_late if policy.late_minutes_from_shift_start
                    else raw_late - policy.office_grace_minutes
                )
        if not use_sessions and status in {"P", "HD"} and out_time is not None:
            early_minutes = max(0, _signed_minutes(out_time, end))
            is_early_mark = early_minutes > policy.office_grace_minutes
    else:
        rule = get_rostered_shift(employee, attendance_date) or employee.shift_rule
        applied_shift = rule.name if rule else ""

        if status in {"P", "HD"}:
            late_minutes, is_late_mark = calculate_late(employee, in_time, policy, rule=rule)
            early_minutes = calculate_early_leave(employee, out_time, rule=rule)
            is_early_mark = bool(rule) and early_minutes > rule.concession_minutes
            overtime = calculate_daily_overtime(
                employee, timedelta(minutes=work_minutes), rule=rule,
            )

        elif status == "WOP" and policy.weekly_off_work == HRPolicy.WeeklyOffWork.OVERTIME:
            overtime = timedelta(minutes=work_minutes)

    if (
        wfh is not None and not wfh_login_mode and worked
        and not wfh.is_full_day and status == "HD"
    ):
        # Approval only: half day from home + the other half in office = full day.
        status = "P"
        work_from_home = True
        applied_shift = f"WFH + {applied_shift}" if applied_shift else "WFH half + office half"

    if used_wfh_times and status in {"P", "HD", "WOP"}:
        work_from_home = True
        applied_shift = f"WFH {applied_shift}" if applied_shift else "Work from home"

    if used_wfh_times and status == "A":
        needs_review = True
        applied_shift = "WFH punches too short"

    if work_from_home and not worked:
        applied_shift = "Work from home" if wfh.is_full_day else "Work from home (half day)"

    if wfh_no_login:
        needs_review = True
        applied_shift = "WFH approved - no punch"

    return {
        "status": status,
        "in_time": bio_in,
        "out_time": bio_out,
        "wfh_in_time": wfh_log.login_time if wfh_log is not None else None,
        "wfh_out_time": wfh_log.logout_time if wfh_log is not None else None,
        "work_duration": timedelta(minutes=work_minutes),
        "overtime_duration": overtime,
        "late_minutes": late_minutes,
        "early_leave_minutes": early_minutes,
        "is_late_mark": is_late_mark,
        "is_early_mark": is_early_mark,
        "missing_punch": missing_punch,
        "extra_day_credit": extra_credit,
        "applied_shift": applied_shift[:40],
        "needs_review": needs_review,
        "work_from_home": work_from_home,
    }


def reevaluate_attendance(record, policy=None):
    """
    Re-apply the rules to an existing Attendance row using its stored
    punches and raw device values. Manual overrides are left untouched.
    Returns True if the record changed.
    """
    if record.manual_override:
        return False

    values = evaluate_day(
        employee=record.employee,
        attendance_date=record.attendance_date,
        device_status=record.raw_status,
        in_time=record.in_time,
        out_time=record.out_time,
        imported_duration=parse_duration_text(record.raw_duration),
        policy=policy,
    )

    changed = False
    for field, value in values.items():
        if getattr(record, field) != value:
            setattr(record, field, value)
            changed = True

    if changed:
        record.save()
    return changed


def recalculate_attendance(queryset, policy=None):
    """Re-apply rules to many records. Returns (checked, changed)."""
    from app.models import HRPolicy

    policy = policy or HRPolicy.get_solo()
    checked = changed = 0
    factory_ranges = {}
    for record in queryset.select_related("employee", "employee__shift_rule", "employee__location"):
        checked += 1
        if reevaluate_attendance(record, policy=policy):
            changed += 1
        emp = record.employee
        if emp.location and emp.location.location_type == "FACTORY":
            lo, hi, _ = factory_ranges.get(emp.pk, (record.attendance_date, record.attendance_date, emp))
            factory_ranges[emp.pk] = (
                min(lo, record.attendance_date), max(hi, record.attendance_date), emp,
            )
    # Factory works 24 hours: pair IN today with OUT tomorrow.
    for lo, hi, emp in factory_ranges.values():
        changed += repair_factory_overnight(emp, lo, hi, policy=policy)
    return checked, changed


def sync_leave_to_attendance(leave):
    """After a leave is approved/rejected, re-evaluate the affected days."""
    from app.models import Attendance

    records = Attendance.objects.filter(
        employee=leave.employee,
        attendance_date__range=[leave.start_date, leave.end_date],
    )
    return recalculate_attendance(records)


def sync_wfh_to_attendance(wfh, policy=None):
    """
    After a work-from-home request is approved or cancelled, re-evaluate the
    affected days. Approved WFH days up to today that have no attendance row
    yet (e.g. no punches and the month not imported) get one, so the day is
    paid. Hand-corrected days are never touched.
    Returns (checked, changed, created).
    """
    from app.models import Attendance, HRPolicy

    policy = policy or HRPolicy.get_solo()
    employee = wfh.employee
    records = Attendance.objects.filter(
        employee=employee,
        attendance_date__range=[wfh.start_date, wfh.end_date],
    )
    checked, changed = recalculate_attendance(records, policy=policy)

    created = 0
    if wfh.status == wfh.Status.APPROVED:
        from django.utils import timezone

        existing = set(records.values_list("attendance_date", flat=True))
        last = min(wfh.end_date, timezone.localdate())
        if employee.exit_date:
            last = min(last, employee.exit_date)
        day = wfh.start_date
        while day <= last:
            if day not in existing:
                values = evaluate_day(employee, day, policy=policy)
                if values["status"] not in {"WO", "H"}:
                    Attendance.objects.create(
                        employee=employee,
                        attendance_date=day,
                        source=Attendance.Source.MANUAL,
                        remarks="Work from home (approved request)",
                        **values,
                    )
                    created += 1
            day += timedelta(days=1)
    return checked, changed, created


def sync_wfh_day(employee, work_date, policy=None):
    """
    Re-apply the rules to one day after a portal login / logout (or an HR
    correction of it). Creates the attendance row if the day has none yet.
    Hand-corrected days are never touched. Returns the Attendance row or None.
    """
    from app.models import Attendance

    record = Attendance.objects.filter(employee=employee, attendance_date=work_date).first()
    if record is not None:
        reevaluate_attendance(record, policy=policy)
        return record
    values = evaluate_day(employee, work_date, policy=policy)
    return Attendance.objects.create(
        employee=employee,
        attendance_date=work_date,
        source=Attendance.Source.MANUAL,
        remarks="Work from home (portal punch)",
        **values,
    )


# ---------------------------------------------------------------------
# Factory: 24-hour working - pair IN today with OUT tomorrow
# ---------------------------------------------------------------------

def pair_factory_punches(punch_datetimes, policy):
    """
    Turn a factory employee's punches (datetimes, any order) into work days.

    The factory runs 24 hours, so a shift can start today and end tomorrow.
    Each shift belongs to the date of its IN punch.

      * IN = a punch; OUT = the next punch within "longest shift" hours.
      * A new IN less than "break gap" minutes after an OUT is a break -
        it stays in the same shift.
      * A punch with no OUT within "longest shift" = missing punch.

    Returns {date: (in_datetime, out_datetime_or_None, punch_count)}.
    """
    max_shift = timedelta(hours=float(policy.factory_max_shift_hours or 16))
    break_gap = timedelta(minutes=policy.factory_break_minutes or 0)

    times = sorted(punch_datetimes)
    shifts = []  # [start, end_or_None, count]
    i = 0
    while i < len(times):
        start = times[i]
        if i + 1 < len(times) and times[i + 1] - start <= max_shift:
            shifts.append([start, times[i + 1], 2])
            i += 2
        else:
            shifts.append([start, None, 1])
            i += 1

    # A short gap after an OUT is a break inside the same shift.
    merged = []
    for shift in shifts:
        if merged:
            prev = merged[-1]
            prev_end = prev[1] or prev[0]
            if (
                shift[0] - prev_end < break_gap
                and (shift[1] or shift[0]) - prev[0] <= max_shift
            ):
                prev[1] = shift[1] or shift[0]
                prev[2] += shift[2]
                continue
        merged.append(shift)

    by_day = {}
    for shift in merged:
        by_day.setdefault(shift[0].date(), []).append(shift)

    days = {}
    for day, day_shifts in by_day.items():
        count = sum(sh[2] for sh in day_shifts)
        complete = [sh for sh in day_shifts if sh[1] is not None]
        if complete:
            # A stray single punch on a day that has a full shift is ignored.
            days[day] = (complete[0][0], complete[-1][1], count)
        else:
            days[day] = (day_shifts[0][0], None, count)
    return days


def repair_factory_overnight(employee, date_from, date_to, policy=None):
    """
    Excel import: a night shift appears as IN on one row and OUT on the next
    day's row. Re-pair the punches of a factory employee across days and
    re-apply the rules. Returns the number of days changed.
    """
    from app.models import Attendance, HRPolicy

    policy = policy or HRPolicy.get_solo()
    if not employee.location or employee.location.location_type != "FACTORY":
        return 0

    margin = timedelta(days=1)
    records = list(
        Attendance.objects.filter(
            employee=employee,
            attendance_date__range=[date_from - margin, date_to + margin],
        ).order_by("attendance_date")
    )
    punches = []
    for rec in records:
        if rec.in_time is not None:
            punches.append(datetime.combine(rec.attendance_date, rec.in_time))
        if rec.out_time is not None:
            out_dt = datetime.combine(rec.attendance_date, rec.out_time)
            if rec.in_time is not None and rec.out_time < rec.in_time:
                out_dt += timedelta(days=1)
            punches.append(out_dt)
    paired = pair_factory_punches(punches, policy)

    changed = 0
    for rec in records:
        if rec.manual_override or not (date_from <= rec.attendance_date <= date_to):
            continue
        start, end, count = paired.get(rec.attendance_date, (None, None, 0))
        new_in = start.time() if start else None
        new_out = end.time() if end else None
        if (new_in, new_out) == (rec.in_time, rec.out_time):
            continue
        # The device judged each day on its own (P / A / HD); only keep
        # off / holiday / leave statuses from it.
        status = normalise_device_status(rec.raw_status)
        values = evaluate_day(
            employee=employee,
            attendance_date=rec.attendance_date,
            device_status=status if status in {"WO", "WOP", "H", "L"} else "",
            in_time=new_in,
            out_time=new_out,
            policy=policy,
        )
        if end is not None and end.date() > rec.attendance_date:
            values["applied_shift"] = f"Night - OUT {end:%d %b %H:%M}"[:40]
        for field, value in values.items():
            setattr(rec, field, value)
        rec.save()
        changed += 1
    return changed
