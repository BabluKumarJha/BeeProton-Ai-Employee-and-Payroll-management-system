"""
Work from home - head office (office) staff only.

HR panel
* Requests tab - requests raised by employees need Approve / Reject.
                 A request HR adds itself is approved straight away
                 (no further action).
* Daily log tab - every WFH day: portal login / logout, hours, what the
                  employee did (optional), attendance status. Excel export.

Employee portal (office staff with an approved WFH day)
* Punch In (start work) / Punch Out (end work), with an optional note of the
  work done. "Punch In again" undoes an accidental Punch Out.
* Signing in to the portal is NOT a punch - it only opens the page (to see
  attendance, payslips...). Only the Punch In / Punch Out buttons count.
* Every press is saved as a raw punch of that employee in PunchLog
  (source "Work from home", shown on the Biometric page with device punches)
  and re-applies the attendance rules to that day.

Branch / plant staff cannot be given work from home - the model refuses it.
Mistakes can be fixed in Django admin (Work from home requests / day logs);
saving or deleting there re-checks the attendance of those days.
"""

import calendar
import ipaddress
from datetime import date, datetime, time, timedelta
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from app.forms import WorkFromHomeForm
from app.models import Attendance, Employee, HRPolicy, PunchLog, WFHDayLog, WorkFromHome
from app.permission import admin_hr_required, employee_required, permission_required
from app.services.hr_rules import (
    get_approved_wfh,
    office_hours,
    get_holiday,
    is_fixed_weekly_off,
    sync_wfh_day,
    sync_wfh_to_attendance,
)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _can(user, perm):
    return user.is_superuser or user.has_perm(f"app.{perm}")


def _valid_ip(value):
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


def _client_ip(request):
    """
    IP address saved with a punch. X-Forwarded-For can be typed by anyone,
    so it is only trusted when BeeProton PeopleDesk runs behind a proxy
    (DJANGO_BEHIND_PROXY=1); anything that is not a real IP is ignored.
    """
    from app.security import client_ip

    return _valid_ip(client_ip(request))


def _now_time():
    return timezone.localtime().time().replace(second=0, microsecond=0)


def _today():
    return timezone.localdate()


WFH_PUNCH_DEVICE = "WFH-PORTAL"


def _mins(t):
    return t.hour * 60 + t.minute


def day_ribbon(employee, in_t, out_t, policy, now_t=None):
    """
    Numbers for the "day ribbon": the office day (start -> end, with the
    half-day split) drawn on a bar one hour wider each side, and the part
    actually worked from home filled in. Percentages are strings for CSS.
    """
    start, end = office_hours(employee) or (time(10, 0), time(19, 0))
    axis0, axis1 = _mins(start) - 60, _mins(end) + 60
    span = max(axis1 - axis0, 1)

    def pct(t):
        return max(0.0, min(100.0, (_mins(t) - axis0) * 100.0 / span))

    def css(value):
        return f"{value:.2f}"

    ribbon = {
        "start": start,
        "end": end,
        "office_left": css(pct(start)),
        "office_width": css(pct(end) - pct(start)),
        "split": None,
        "worked": False,
    }
    from app.services.hr_rules import office_split_time

    split = office_split_time(start, end, policy) if policy.office_half_day_after_minutes else None
    if split:
        ribbon["split"] = split
        ribbon["split_left"] = css(pct(split))
    if in_t is not None:
        finish = out_t or now_t or in_t
        ribbon.update({
            "worked": True,
            "open": out_t is None,
            "work_left": css(pct(in_t)),
            "work_width": css(max(pct(finish) - pct(in_t), 0.8)),
            "late": _mins(in_t) > _mins(start) + (policy.office_grace_minutes or 0),
            "early": out_t is not None and _mins(out_t) < _mins(end),
            "work_label": (
                f"{in_t:%H:%M} to {out_t:%H:%M}" if out_t is not None else f"from {in_t:%H:%M}"
            ),
        })
    return ribbon


def _record_punch(request, employee, direction, note=""):
    """Store the button press as a raw punch of the employee (PunchLog)."""
    now = timezone.localtime()
    moment = timezone.make_aware(
        datetime.combine(
            _today(),
            _now_time().replace(second=now.second, microsecond=now.microsecond),
        ),
        timezone.get_current_timezone(),
    )
    ip = _client_ip(request) or "-"
    PunchLog.objects.get_or_create(
        employee_code=employee.emp_id,
        punch_time=moment,
        device_serial=WFH_PUNCH_DEVICE,
        defaults={
            "employee": employee,
            "direction": direction,
            "source": PunchLog.Source.WFH,
            "raw": f"Work from home portal punch {direction}; ip={ip}{'; ' + note if note else ''}"[:500],
        },
    )


def _sync_message(request, wfh):
    checked, changed, created = sync_wfh_to_attendance(wfh)
    parts = []
    if checked:
        parts.append(f"{checked} attendance day(s) re-checked, {changed} changed")
    if created:
        parts.append(f"{created} day(s) added to attendance")
    if parts:
        messages.info(
            request,
            "; ".join(parts) + ". Hand-corrected days were not touched. "
            "Re-generate payroll if that month was already generated.",
        )


def _mark_reviewed(request, wfh, status):
    wfh.status = status
    wfh.reviewed_on = timezone.now()
    wfh.reviewed_by = request.user.get_username()
    remarks = request.POST.get("remarks", "").strip()
    if remarks:
        wfh.remarks = remarks


def _month_bounds(month_text):
    """'YYYY-MM' -> (first day, last day) or None."""
    try:
        year, mon = (int(x) for x in month_text.split("-"))
        return date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1])
    except (ValueError, TypeError, AttributeError):
        return None


# ---------------------------------------------------------------------
# HR panel
# ---------------------------------------------------------------------

@admin_hr_required
def wfh_list(request):
    can_add = _can(request.user, "add_workfromhome")
    can_approve = _can(request.user, "approve_wfh")
    tab = "daily" if request.GET.get("tab") == "daily" else "requests"

    if request.method == "POST":
        if not can_add:
            messages.error(request, "You do not have permission to add work from home.")
            return redirect("app:wfh_list")

        form = WorkFromHomeForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                wfh = form.save(commit=False)
                wfh.source = WorkFromHome.Source.HR
                if can_approve:
                    # Added by HR = approved, nothing more to do.
                    _mark_reviewed(request, wfh, WorkFromHome.Status.APPROVED)
                    wfh.save()
                    _sync_message(request, wfh)
                    messages.success(
                        request,
                        f"Work from home approved for {wfh.employee.name} "
                        f"({wfh.start_date:%d %b} - {wfh.end_date:%d %b %Y}).",
                    )
                else:
                    wfh.status = WorkFromHome.Status.PENDING
                    wfh.save()
                    messages.success(
                        request,
                        f"Work from home added for {wfh.employee.name}. "
                        "It needs approval by HR Manager / HR Executive.",
                    )
            return redirect("app:wfh_list")
    else:
        form = WorkFromHomeForm()

    today = timezone.localdate()
    all_requests = WorkFromHome.objects.all()
    counts = {
        "all": all_requests.count(),
        "pending": all_requests.filter(status=WorkFromHome.Status.PENDING).count(),
        "approved": all_requests.filter(status=WorkFromHome.Status.APPROVED).count(),
        "today": all_requests.filter(
            status=WorkFromHome.Status.APPROVED, start_date__lte=today, end_date__gte=today,
        ).count(),
        "punched_in_now": WFHDayLog.objects.filter(work_date=today, logout_time__isnull=True).count(),
    }

    context = {
        "tab": tab,
        "form": form,
        "can_add": can_add,
        "can_approve": can_approve,
        "counts": counts,
        "today": today,
    }

    if tab == "daily" and not _can(request.user, "view_wfhdaylog"):
        messages.error(request, "You do not have permission to see work-from-home punches.")
        tab = context["tab"] = "requests"

    if tab == "daily":
        logs, filters = _filtered_logs(request)
        context.update(filters)
        policy = HRPolicy.get_solo()
        now_t = _now_time()
        rows = _with_attendance(list(logs[:1000]))
        for log in rows:
            log.ribbon = day_ribbon(
                log.employee, log.login_time, log.logout_time, policy,
                now_t=now_t if log.work_date == today else None,
            )
        context["logs"] = rows
        context["office_staff"] = Employee.objects.filter(
            location__location_type="HO",
        ).order_by("name")
        context["export_query"] = request.GET.urlencode()
    else:
        requests_qs = WorkFromHome.objects.select_related("employee")
        status = request.GET.get("status", "").strip().upper()
        if status in WorkFromHome.Status.values:
            requests_qs = requests_qs.filter(status=status)
        month = request.GET.get("month", "").strip()
        bounds = _month_bounds(month) if month else None
        if bounds:
            requests_qs = requests_qs.filter(start_date__lte=bounds[1], end_date__gte=bounds[0])
        else:
            month = ""
        q = request.GET.get("q", "").strip()
        if q:
            requests_qs = requests_qs.filter(
                Q(employee__name__icontains=q) | Q(employee__emp_id__icontains=q) | Q(reason__icontains=q)
            )
        context.update({
            "wfh_requests": requests_qs[:500],
            "status": status,
            "status_choices": WorkFromHome.Status.choices,
            "month": month,
            "q": q,
        })

    return render(request, "app/wfh_list.html", context)


MAX_LOG_RANGE_DAYS = 366


def _safe_date(value):
    try:
        return parse_date((value or "").strip())
    except ValueError:  # well formed but impossible, e.g. 2026-13-45
        return None


def _filtered_logs(request):
    today = timezone.localdate()
    date_from = _safe_date(request.GET.get("from")) or today - timedelta(days=6)  # last 7 days
    date_to = _safe_date(request.GET.get("to")) or today
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    if (date_to - date_from).days > MAX_LOG_RANGE_DAYS:
        date_from = date_to - timedelta(days=MAX_LOG_RANGE_DAYS)
    employee_id = request.GET.get("employee", "").strip()

    logs = WFHDayLog.objects.select_related("employee", "employee__location").filter(
        work_date__range=[date_from, date_to],
    )
    if employee_id.isdigit():
        logs = logs.filter(employee_id=employee_id)
    filters = {"date_from": date_from, "date_to": date_to, "employee_id": employee_id}
    return logs.order_by("-work_date", "employee__name"), filters


def _with_attendance(logs):
    """Attach the attendance row of each log's day (log.attendance)."""
    if not logs:
        return logs
    rows = Attendance.objects.filter(
        employee_id__in={log.employee_id for log in logs},
        attendance_date__in={log.work_date for log in logs},
    )
    by_key = {(a.employee_id, a.attendance_date): a for a in rows}
    for log in logs:
        log.attendance = by_key.get((log.employee_id, log.work_date))
    return logs


@permission_required("app.view_wfhdaylog")
def wfh_log_export(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    logs, filters = _filtered_logs(request)
    logs = _with_attendance(list(logs))

    wb = Workbook()
    ws = wb.active
    ws.title = "WFH daily log"
    headers = [
        "Date", "Emp ID", "Name", "Punch in", "Punch out", "Hours",
        "Attendance", "Work done (optional)", "Punch in IP", "Punch out IP", "Corrected by HR",
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for log in logs:
        att = log.attendance
        ws.append([
            log.work_date,
            log.employee.emp_id,
            log.employee.name,
            log.login_time.strftime("%H:%M") if log.login_time else "",
            log.logout_time.strftime("%H:%M") if log.logout_time else "",
            round(log.worked_minutes / 60, 2) if log.worked_minutes else "",
            att.get_status_display() if att else "",
            log.work_summary,
            log.login_ip or "",
            log.logout_ip or "",
            log.edited_by,
        ])
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"  # always plain text, never a formula
    widths = [12, 10, 24, 8, 8, 7, 14, 60, 15, 15, 15]
    for i, width in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = width
    for row in ws.iter_rows(min_row=2, max_col=1):
        row[0].number_format = "DD-MM-YYYY"

    buffer = BytesIO()
    wb.save(buffer)
    name = f"wfh_log_{filters['date_from']:%Y%m%d}_{filters['date_to']:%Y%m%d}.xlsx"
    response = HttpResponse(buffer.getvalue(), content_type=XLSX)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@require_POST
@permission_required("app.approve_wfh")
def wfh_approve(request, pk):
    wfh = get_object_or_404(WorkFromHome.objects.select_related("employee"), pk=pk)
    if wfh.status != WorkFromHome.Status.PENDING:
        messages.warning(request, "Only pending requests can be approved.")
        return redirect("app:wfh_list")
    try:
        with transaction.atomic():
            _mark_reviewed(request, wfh, WorkFromHome.Status.APPROVED)
            wfh.save()
            _sync_message(request, wfh)
    except ValidationError as exc:
        messages.error(request, "Could not approve: " + "; ".join(exc.messages))
        return redirect("app:wfh_list")
    messages.success(request, f"Work from home approved for {wfh.employee.name}.")
    return redirect("app:wfh_list")


@require_POST
@permission_required("app.approve_wfh")
def wfh_reject(request, pk):
    wfh = get_object_or_404(WorkFromHome.objects.select_related("employee"), pk=pk)
    if wfh.status != WorkFromHome.Status.PENDING:
        messages.warning(request, "Only pending requests can be rejected.")
        return redirect("app:wfh_list")
    _mark_reviewed(request, wfh, WorkFromHome.Status.REJECTED)
    wfh.save()
    messages.success(request, f"Work-from-home request of {wfh.employee.name} rejected.")
    return redirect("app:wfh_list")


# ---------------------------------------------------------------------
# Employee portal
# ---------------------------------------------------------------------

def portal_wfh_today(employee, policy=None):
    """
    Everything the portal needs for today's WFH card.
    Returns None when the employee is not office staff.
    """
    if employee.staff_group != "HO":
        return None
    policy = policy or HRPolicy.get_solo()
    today = _today()
    wfh = get_approved_wfh(employee, today)
    log = WFHDayLog.objects.filter(employee=employee, work_date=today).first()

    blocked = ""
    if not employee.is_active:
        blocked = "Your employee record is not active. Please contact HR."
    elif wfh is None:
        blocked = "You have no approved work from home for today."
    elif get_holiday(employee, today) is not None:
        blocked = "Today is a company holiday."
    elif is_fixed_weekly_off(employee, today, policy):
        blocked = "Today is your weekly off."

    recent = list(WFHDayLog.objects.filter(employee=employee).order_by("-work_date")[:10])
    for item in recent:
        item.ribbon = day_ribbon(employee, item.login_time, item.logout_time, policy)
    now_t = _now_time()
    tz = timezone.get_current_timezone()
    punched_in_ms = None
    if log is not None and log.logout_time is None:
        punched_in_ms = int(
            timezone.make_aware(datetime.combine(today, log.login_time), tz).timestamp() * 1000
        )
    return {
        "today": today,
        "now_time": now_t,
        "tz": settings.TIME_ZONE,
        "server_now_ms": int(timezone.now().timestamp() * 1000),
        "punched_in_ms": punched_in_ms,
        "wfh": wfh,
        "log": log,
        "ribbon": day_ribbon(
            employee,
            log.login_time if log else None,
            log.logout_time if log else None,
            policy,
            now_t=now_t,
        ),
        "blocked": blocked,
        "can_login": not blocked and log is None,
        "can_logout": not blocked and log is not None and log.logout_time is None,
        "can_resume": not blocked and log is not None and log.logout_time is not None,
        "login_required": policy.wfh_attendance_mode == HRPolicy.WFHAttendanceMode.LOGIN,
        "recent_logs": recent,
    }


def _portal_redirect():
    return redirect(reverse("app:employee_self_dashboard") + "#wfh-today")


@require_POST
@employee_required
def wfh_punch_in(request, employee_login=None):
    employee = employee_login.employee
    info = portal_wfh_today(employee)
    if info is None or not info["can_login"]:
        reason = (info or {}).get("blocked") or "You have already punched in today."
        messages.error(request, f"Cannot punch in: {reason}")
        return _portal_redirect()

    punch_time = _now_time()
    try:
        with transaction.atomic():
            WFHDayLog.objects.create(
                employee=employee,
                work_date=info["today"],
                wfh_request=info["wfh"],
                login_time=punch_time,
                login_ip=_client_ip(request),
            )
            _record_punch(request, employee, PunchLog.Direction.IN)
            sync_wfh_day(employee, info["today"])
    except (IntegrityError, ValidationError):
        # Double click / two tabs: the first press already punched in.
        messages.info(request, "You are already punched in for today.")
        return _portal_redirect()
    messages.success(request, f"Punched in at {punch_time:%H:%M} (work from home). Have a good day!")
    return _portal_redirect()


@require_POST
@employee_required
def wfh_punch_out(request, employee_login=None):
    employee = employee_login.employee
    info = portal_wfh_today(employee)
    if info is None or not info["can_logout"]:
        messages.error(request, "You have not punched in today.")
        return _portal_redirect()

    log = info["log"]
    summary = request.POST.get("work_summary", "").strip()
    if len(summary) > WFHDayLog.SUMMARY_MAX_LENGTH:
        messages.error(
            request,
            f"Your note is {len(summary)} characters; keep it under "
            f"{WFHDayLog.SUMMARY_MAX_LENGTH}. You are still punched in.",
        )
        return _portal_redirect()
    with transaction.atomic():
        log.logout_time = max(_now_time(), log.login_time)
        log.logout_ip = _client_ip(request)
        if summary:
            log.work_summary = summary
        log.save()
        _record_punch(request, employee, PunchLog.Direction.OUT)
        sync_wfh_day(employee, info["today"])
    messages.success(
        request,
        f"Punched out at {log.logout_time:%H:%M} ({log.worked_hours_text} worked from home).",
    )
    return _portal_redirect()


@require_POST
@employee_required
def wfh_punch_again(request, employee_login=None):
    """Punched out by mistake: punch in again (first Punch In time is kept)."""
    employee = employee_login.employee
    info = portal_wfh_today(employee)
    if info is None or not info["can_resume"]:
        messages.error(request, "You have not punched out yet.")
        return _portal_redirect()
    log = info["log"]
    with transaction.atomic():
        log.logout_time = None
        log.logout_ip = None
        log.save()
        _record_punch(request, employee, PunchLog.Direction.IN, note="punch in again")
        sync_wfh_day(employee, info["today"])
    messages.success(request, "Punched in again - remember to Punch Out at the end of the day.")
    return _portal_redirect()


@require_POST
@employee_required
def wfh_portal_note(request, employee_login=None):
    """Save / change today's (optional) note of work done."""
    employee = employee_login.employee
    log = WFHDayLog.objects.filter(employee=employee, work_date=_today()).first()
    if log is None:
        messages.error(request, "Punch In first.")
        return _portal_redirect()
    summary = request.POST.get("work_summary", "").strip()
    if len(summary) > WFHDayLog.SUMMARY_MAX_LENGTH:
        messages.error(
            request,
            f"Your note is {len(summary)} characters; keep it under {WFHDayLog.SUMMARY_MAX_LENGTH}.",
        )
        return _portal_redirect()
    log.work_summary = summary
    log.save()
    messages.success(request, "Work note saved.")
    return _portal_redirect()
