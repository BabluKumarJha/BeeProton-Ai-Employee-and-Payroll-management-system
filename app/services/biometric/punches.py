"""
Raw punch storage and punch -> daily Attendance building.

Every way of receiving punches (vendor API pull, device push, REST API)
ends up calling `store_punches()` and then `build_attendance()`, so the
attendance rules in app/services/hr_rules.py are applied identically to
live punches and to the monthly Excel import.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y %I:%M:%S %p",
    "%m/%d/%Y %I:%M %p",
    "%d %b %Y %H:%M:%S",
    "%d %b %Y %H:%M",
)

IN_WORDS = {"IN", "I", "0", "CHECKIN", "CHECK-IN", "C/IN", "4"}
OUT_WORDS = {"OUT", "O", "1", "CHECKOUT", "CHECK-OUT", "C/OUT", "5"}


def parse_punch_datetime(value):
    """String/datetime -> timezone-aware datetime (device time is local)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        # ISO with offset / Z
        if text.endswith("Z") or "+" in text[10:]:
            try:
                return datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                pass
        dt = None
        for fmt in DATETIME_FORMATS:
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def parse_direction(value):
    word = str(value or "").strip().upper().replace(" ", "")
    if word in IN_WORDS:
        return "IN"
    if word in OUT_WORDS:
        return "OUT"
    return ""


def normalise_code(code):
    return str(code or "").strip()


class EmployeeMatcher:
    """Match device user IDs to Employee.emp_id (tolerates leading zeros)."""

    def __init__(self):
        from app.models import Employee

        self.by_code = {}
        for pk, emp_id in Employee.objects.values_list("pk", "emp_id"):
            code = normalise_code(emp_id)
            self.by_code[code] = pk
            self.by_code.setdefault(code.lstrip("0") or "0", pk)

    def match(self, code):
        code = normalise_code(code)
        return self.by_code.get(code) or self.by_code.get(code.lstrip("0") or "0")


def get_or_register_device(serial, ip=None, auto_approve=True):
    from app.models import BiometricDevice

    serial = (serial or "").strip()
    if not serial:
        return None
    device, created = BiometricDevice.objects.get_or_create(
        serial_number=serial,
        defaults={"is_approved": auto_approve, "name": f"Device {serial}"},
    )
    fields = ["last_seen"]
    device.last_seen = timezone.now()
    # An approved device keeps the IP it was first seen on, so a fake device
    # copying its serial number from another IP can be refused (see
    # views_biometric.adms_cdata). HR clears it by Block -> Approve.
    if ip and (not device.is_approved or not device.ip_address):
        device.ip_address = ip
        fields.append("ip_address")
    device.save(update_fields=fields)
    return device


def store_punches(records, source, device=None):
    """
    records: iterable of dicts with keys
        code (str), time (str|datetime), direction (optional),
        serial (optional), raw (optional)
    Returns dict(received, new, duplicates, invalid, affected) where
    affected = {(employee_pk, date), ...} for attendance rebuilding.
    """
    from app.models import PunchLog

    matcher = EmployeeMatcher()
    devices = {}
    if device is not None:
        devices[device.serial_number] = device

    result = {"received": 0, "new": 0, "duplicates": 0, "invalid": 0, "affected": set()}
    latest_by_device = {}

    for rec in records:
        result["received"] += 1
        code = normalise_code(rec.get("code"))
        when = parse_punch_datetime(rec.get("time"))
        if not code or when is None:
            result["invalid"] += 1
            continue

        serial = (rec.get("serial") or (device.serial_number if device else "")).strip()
        dev = devices.get(serial)
        if dev is None and serial:
            dev = get_or_register_device(serial, auto_approve=(source != "ADMS"))
            devices[serial] = dev

        employee_pk = matcher.match(code)
        try:
            with transaction.atomic():
                PunchLog.objects.create(
                    employee_code=code,
                    employee_id=employee_pk,
                    punch_time=when,
                    direction=parse_direction(rec.get("direction")),
                    device=dev,
                    device_serial=serial,
                    source=source,
                    raw=str(rec.get("raw", ""))[:500],
                )
        except IntegrityError:
            result["duplicates"] += 1
            continue

        result["new"] += 1
        if employee_pk:
            local = timezone.localtime(when)
            result["affected"].add((employee_pk, local.date()))
            # night-shift punches may belong to the previous day
            result["affected"].add((employee_pk, local.date() - timedelta(days=1)))
        if dev is not None:
            if dev.pk not in latest_by_device or when > latest_by_device[dev.pk][1]:
                latest_by_device[dev.pk] = (dev, when)

    for dev, when in latest_by_device.values():
        if dev.last_punch_at is None or when > dev.last_punch_at:
            dev.last_punch_at = when
            dev.save(update_fields=["last_punch_at"])

    return result


def link_unmatched_punches():
    """Attach punches whose code now matches a (newly added) employee."""
    from app.models import PunchLog

    matcher = EmployeeMatcher()
    linked = 0
    for punch in PunchLog.objects.filter(employee__isnull=True).only("id", "employee_code"):
        pk = matcher.match(punch.employee_code)
        if pk:
            PunchLog.objects.filter(pk=punch.pk).update(employee_id=pk)
            linked += 1
    return linked


# ---------------------------------------------------------------------
# Punches -> Attendance
# ---------------------------------------------------------------------

def _minutes(t):
    return t.hour * 60 + t.minute


def work_date_for(local_dt, shift, cutoff_hours):
    """Calendar date a punch belongs to (handles night shifts)."""
    if shift and shift.shift_end < shift.shift_start:
        cutoff = min(
            _minutes(shift.shift_end) + cutoff_hours * 60,
            _minutes(shift.shift_start) - 60,
        )
        if _minutes(local_dt.time()) < cutoff:
            return local_dt.date() - timedelta(days=1)
    return local_dt.date()


def _dedupe(times, gap_minutes):
    result = []
    for t in sorted(times):
        if result and (t - result[-1]) < timedelta(minutes=gap_minutes):
            continue
        result.append(t)
    return result


def _employees_on_biometric():
    """Employees for whom 'no punch' really means 'did not come'."""
    from app.models import BiometricDevice, Employee, PunchLog

    device_locations = BiometricDevice.objects.filter(
        is_approved=True, location__isnull=False,
    ).values_list("location_id", flat=True)
    punched = PunchLog.objects.filter(employee__isnull=False).exclude(
        source=PunchLog.Source.WFH,
    ).values_list(
        "employee_id", flat=True,
    ).distinct()
    return Employee.objects.filter(
        Q(location_id__in=list(device_locations)) | Q(pk__in=list(punched))
    )


def build_attendance(date_from, date_to, employee_ids=None, settings=None, policy=None):
    """
    Create/update Attendance rows for [date_from, date_to] from stored punches.

    * IN = first punch of the work day, OUT = last punch (a single punch
      = missing punch -> HR Policy decides, default Half Day).
    * Days HR corrected by hand are never changed.
    * Excel-imported days with no live punches are left as they are.
    * Past days without punches are marked by the rules (Absent / WO /
      Holiday / Leave) only for employees who are on biometric.
    Returns number of attendance rows created/updated.
    """
    from app.models import Attendance, BiometricSettings, Employee, HRPolicy, PunchLog
    from app.services.hr_rules import evaluate_day, pair_factory_punches

    settings = settings or BiometricSettings.get_solo()
    policy = policy or HRPolicy.get_solo()
    tz = timezone.get_current_timezone()
    today = timezone.localdate()

    start_dt = timezone.make_aware(datetime.combine(date_from, time.min), tz)
    end_dt = timezone.make_aware(datetime.combine(date_to + timedelta(days=1), time.min), tz)
    end_dt += timedelta(hours=settings.overnight_cutoff_hours + 12)
    # Factory (24 h): a shift that started the day before may end on date_from.
    start_dt -= timedelta(hours=float(policy.factory_max_shift_hours or 16))

    punches = PunchLog.objects.filter(
        employee__isnull=False,
        punch_time__gte=start_dt,
        punch_time__lt=end_dt,
    ).filter(Q(device__isnull=True) | Q(device__is_approved=True)).exclude(
        # Work-from-home portal punches are applied through the WFH day log
        # (services/hr_rules.py), not as office biometric punches.
        source=PunchLog.Source.WFH,
    )
    if employee_ids is not None:
        punches = punches.filter(employee_id__in=employee_ids)

    employees = {
        e.pk: e for e in Employee.objects.select_related("shift_rule", "location").filter(
            pk__in=set(punches.values_list("employee_id", flat=True))
        )
    }

    if settings.mark_absent_without_punch:
        bio = _employees_on_biometric().filter(is_active=True).select_related("shift_rule", "location")
        if employee_ids is not None:
            bio = bio.filter(pk__in=employee_ids)
        for e in bio:
            employees.setdefault(e.pk, e)

    def is_factory(emp):
        return bool(emp.location and emp.location.location_type == "FACTORY")

    by_emp_day = defaultdict(list)
    factory_punches = defaultdict(list)
    for emp_id, when in punches.values_list("employee_id", "punch_time"):
        emp = employees.get(emp_id)
        if emp is None:
            continue
        local = timezone.localtime(when, tz)
        if is_factory(emp):
            factory_punches[emp_id].append(local)
            continue
        day = work_date_for(local, emp.shift_rule, settings.overnight_cutoff_hours)
        by_emp_day[(emp_id, day)].append(local)

    # Factory works 24 hours: IN today + OUT tomorrow = one day (day of the IN).
    factory_days = {
        emp_id: pair_factory_punches(
            _dedupe(times, settings.duplicate_punch_minutes), policy,
        )
        for emp_id, times in factory_punches.items()
    }

    existing = {
        (a.employee_id, a.attendance_date): a
        for a in Attendance.objects.filter(
            employee_id__in=list(employees),
            attendance_date__range=[date_from, date_to],
        )
    }

    changed = 0
    day = date_from
    while day <= date_to:
        for emp in employees.values():
            if emp.joining_date and day < emp.joining_date:
                continue
            if emp.exit_date and day > emp.exit_date:
                continue

            record = existing.get((emp.pk, day))
            if record is not None and record.manual_override:
                continue

            if is_factory(emp):
                first, last, count = factory_days.get(emp.pk, {}).get(day, (None, None, 0))
                times = [t for t in (first, last) if t is not None]
            else:
                times = _dedupe(by_emp_day.get((emp.pk, day), []), settings.duplicate_punch_minutes)
                count = len(times)

            if not times:
                if record is not None and record.source != Attendance.Source.PUNCH:
                    continue  # keep Excel-imported day
                if record is None and not (settings.mark_absent_without_punch and day < today):
                    continue
                in_time = out_time = None
            else:
                in_time = times[0].time().replace(second=0, microsecond=0)
                out_time = (
                    times[-1].time().replace(second=0, microsecond=0)
                    if len(times) > 1 else None
                )

            values = evaluate_day(
                employee=emp,
                attendance_date=day,
                device_status="",
                in_time=in_time,
                out_time=out_time,
                policy=policy,
            )
            if is_factory(emp) and len(times) > 1 and times[-1].date() > day:
                values["applied_shift"] = f"Night - OUT {times[-1]:%d %b %H:%M}"[:40]
            values.update({
                "source": Attendance.Source.PUNCH,
                "punch_count": count if times else 0,
                "shift_code": emp.shift_rule.code if emp.shift_rule else "",
                "raw_status": "",
                "raw_duration": "",
            })

            if record is None:
                Attendance.objects.create(employee=emp, attendance_date=day, **values)
                changed += 1
            else:
                dirty = False
                for field, value in values.items():
                    if getattr(record, field) != value:
                        setattr(record, field, value)
                        dirty = True
                if dirty:
                    record.save()
                    changed += 1
        day += timedelta(days=1)

    return changed


def rebuild_for_affected(affected, settings=None):
    """Rebuild only the employee-days touched by newly stored punches."""
    if not affected:
        return 0
    from app.models import BiometricSettings

    settings = settings or BiometricSettings.get_solo()
    if not settings.auto_build_attendance:
        return 0

    today = timezone.localdate()
    by_employee = defaultdict(set)
    for emp_pk, day in affected:
        if day <= today:
            by_employee[emp_pk].add(day)

    changed = 0
    for emp_pk, days in by_employee.items():
        changed += build_attendance(
            min(days), max(days), employee_ids=[emp_pk], settings=settings,
        )
    return changed
