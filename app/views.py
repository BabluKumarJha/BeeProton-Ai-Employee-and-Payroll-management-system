import calendar
import logging
from datetime import date
from urllib.parse import urlparse

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from app.crypto import normalize_phone, phone_index
from app.forms import (
    AttendanceEditForm,
    AttendanceImportForm,
    EmployeeDisableForm,
    EmployeeEnableForm,
    EmployeeHRForm,
    EmployeeImportForm,
    HRPolicyForm,
    LeaveApplyForm,
    WorkFromHomeForm,
)
from app.models import (
    EXIT_REASON_DEFAULT_REHIRE,
    Attendance,
    AttendanceImport,
    Employee,
    EmployeeImport,
    EmployeeLogin,
    EmployeeStatusLog,
    HRPolicy,
    RehireStatus,
    LeaveRequest,
    Location,
    Payroll,
    ShiftRule,
    WorkFromHome,
)
from app.permission import (
    PORTAL_EMPLOYEE,
    PORTAL_HR,
    admin_hr_required,
    in_employee_portal,
    set_login_portal,
    employee_required,
    get_employee_login_profile,
    permission_required,
    user_can_access_hr_panel,
    user_can_view_payroll,
)
from app.audit import audit_log
from app.hr_rules_layout import DEFAULT_TAB, FORM_TABS, build_tabs, pick_tab
from app.login_guard import clear_lockout, lockout_message, seconds_locked
from app.salary_slip_pdf import render_salary_slip_pdf
from app.services.attendance_importer import import_attendance_file
from app.views_wfh import portal_wfh_today
from app.services.employee_accounts import create_employee_login
from app.services.employee_importer import import_employees
from app.services.attendance_calendar import month_people
from app.services.hr_rules import (
    evaluate_day,
    recalculate_attendance,
    sync_leave_to_attendance,
)
from app.services.payroll import calculate_payroll, save_payroll

logger = logging.getLogger(__name__)



# ---------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------

def _year_month_from_request(request, default=None):
    today = default or timezone.localdate()

    try:
        year = int(request.GET.get("year") or today.year)
    except (TypeError, ValueError):
        year = today.year

    try:
        month = int(request.GET.get("month") or today.month)
    except (TypeError, ValueError):
        month = today.month

    if not 1 <= month <= 12:
        month = today.month
    if not 2000 <= year <= 2100:
        year = today.year

    return year, month


def _latest_attendance_month():
    latest = Attendance.objects.order_by("-attendance_date").values_list(
        "attendance_date", flat=True,
    ).first()
    return latest or timezone.localdate()


def _percent(part, whole):
    return round(part * 100 / whole) if whole else 0


# ---------------------------------------------------------------------
# DASHBOARD
# ---------------------------------------------------------------------

@admin_hr_required
def dashboard(request):
    # Attendance is imported from the biometric report in batches, so
    # "today" is usually empty - show the latest day that has data.
    as_of = _latest_attendance_month()

    day_records = Attendance.objects.filter(attendance_date=as_of)
    counts = dict(
        day_records.values_list("status").annotate(n=Count("id"))
    )

    present = counts.get("P", 0) + counts.get("HD", 0) + counts.get("WOP", 0)
    on_leave = counts.get("L", 0) + counts.get("LOP", 0)
    absent = counts.get("A", 0)
    total_marked = sum(counts.values())

    pending_wfh = WorkFromHome.objects.filter(status=WorkFromHome.Status.PENDING).count()

    context = {
        "as_of": as_of,
        "total_employees": Employee.objects.filter(is_active=True).count(),
        "present_today": present,
        "on_leave_today": on_leave,
        "absent_today": absent,
        "present_percentage": _percent(present, total_marked),
        "leave_percentage": _percent(on_leave, total_marked),
        "absent_percentage": _percent(absent, total_marked),
        "pending_leaves": LeaveRequest.objects.filter(
            status=LeaveRequest.Status.PENDING,
        ).count(),
        "pending_wfh": pending_wfh,
        "wfh_today": WorkFromHome.objects.filter(
            status=WorkFromHome.Status.APPROVED,
            start_date__lte=as_of,
            end_date__gte=as_of,
        ).count(),
        "pending_tasks_count": LeaveRequest.objects.filter(
            status=LeaveRequest.Status.PENDING,
        ).count() + pending_wfh,
        "recent_attendance": (
            Attendance.objects
            .select_related("employee")
            .order_by("-attendance_date", "-id")[:10]
        ),
    }

    return render(request, "app/hr_dashboard.html", context)


# Old URL name support
home = dashboard


# ---------------------------------------------------------------------
# LEAVES
# ---------------------------------------------------------------------

@admin_hr_required
def leave_list(request):
    leave_requests = (
        LeaveRequest.objects
        .select_related("employee")
        .order_by("-applied_on")
    )

    status = request.GET.get("status", "").strip().upper()
    if status in LeaveRequest.Status.values:
        leave_requests = leave_requests.filter(status=status)

    can_approve = request.user.is_superuser or request.user.has_perm("app.approve_leave")

    return render(
        request,
        "app/leave_list.html",
        {
            "leave_requests": leave_requests[:500],
            "can_approve": can_approve,
        },
    )


def _leave_used_days(employee, leave_type, year, exclude_pk=None):
    total = 0
    for leave in LeaveRequest.objects.filter(
        employee=employee,
        leave_type=leave_type,
        status=LeaveRequest.Status.APPROVED,
        start_date__year=year,
    ).exclude(pk=exclude_pk):
        total += leave.days
    return total


@require_POST
@permission_required("app.approve_leave")
def leave_approve(request, pk):
    leave_obj = get_object_or_404(LeaveRequest.objects.select_related("employee"), pk=pk)

    if leave_obj.status != LeaveRequest.Status.PENDING:
        messages.warning(request, "Only pending leave requests can be approved.")
        return redirect("app:leave_list")

    policy = HRPolicy.get_solo()
    quota = policy.leave_quota_for(leave_obj.leave_type)
    if quota:
        used = _leave_used_days(
            leave_obj.employee, leave_obj.leave_type,
            leave_obj.start_date.year, exclude_pk=leave_obj.pk,
        )
        if used + leave_obj.days > quota:
            messages.error(
                request,
                f"{leave_obj.employee.name} has only {max(0, quota - used)} "
                f"{leave_obj.get_leave_type_display()} day(s) left this year "
                f"(quota {quota}). Change the type to Unpaid Leave or reject.",
            )
            return redirect("app:leave_list")

    with transaction.atomic():
        leave_obj.status = LeaveRequest.Status.APPROVED
        leave_obj.reviewed_on = timezone.now()
        leave_obj.reviewed_by = request.user.get_username()
        leave_obj.remarks = request.POST.get("remarks", "").strip() or leave_obj.remarks
        leave_obj.save()
        sync_leave_to_attendance(leave_obj)

    messages.success(request, "Leave approved. Attendance for those days was updated.")
    return redirect("app:leave_list")


@require_POST
@permission_required("app.approve_leave")
def leave_reject(request, pk):
    leave_obj = get_object_or_404(LeaveRequest, pk=pk)

    if leave_obj.status != LeaveRequest.Status.PENDING:
        messages.warning(request, "Only pending leave requests can be rejected.")
        return redirect("app:leave_list")

    leave_obj.status = LeaveRequest.Status.REJECTED
    leave_obj.reviewed_on = timezone.now()
    leave_obj.reviewed_by = request.user.get_username()
    leave_obj.remarks = request.POST.get("remarks", "").strip() or leave_obj.remarks
    leave_obj.save()

    messages.success(request, "Leave rejected.")
    return redirect("app:leave_list")


# ---------------------------------------------------------------------
# ATTENDANCE
# ---------------------------------------------------------------------

def attendance_calendar(request):
    """Monthly calendar: people x days, one coloured cell per attendance day."""
    from app.services.attendance_calendar import build_month_grid, month_from_params

    year, month = month_from_params(request.GET)
    query = request.GET.get("q", "").strip()
    location_id = request.GET.get("location", "")

    people = month_people(year, month, query=query, location_id=location_id)
    page_obj = Paginator(people, 25).get_page(request.GET.get("page"))
    can_edit = request.user.is_superuser or request.user.has_perm("app.change_attendance")
    grid = build_month_grid(year, month, list(page_obj.object_list), can_edit=can_edit)

    keep = request.GET.copy()
    for key in ("page", "year", "month"):
        keep.pop(key, None)

    return render(request, "app/attendance_calendar.html", {
        **grid,
        "page_obj": page_obj,
        "is_paginated": page_obj.has_other_pages(),
        "filter_qs": keep.urlencode(),
        "query": query,
        "location_id": location_id,
        "locations": Location.objects.order_by("name"),
        "can_import": request.user.is_superuser or request.user.has_perm("app.import_attendance"),
    })


@admin_hr_required
def attendance_list(request):
    if request.GET.get("view") != "list":
        return attendance_calendar(request)
    records = Attendance.objects.select_related("employee").order_by(
        "-attendance_date",
        "employee__name",
    )

    query = request.GET.get("q", "").strip()
    employee_id = request.GET.get("employee")
    status = request.GET.get("status")
    from_date = parse_date(request.GET.get("from_date", ""))
    to_date = parse_date(request.GET.get("to_date", ""))

    if query:
        records = records.filter(
            Q(employee__name__icontains=query)
            | Q(employee__emp_id__icontains=query),
        )

    if employee_id and employee_id.isdigit():
        records = records.filter(employee_id=employee_id)

    if status == "MISSING":
        records = records.filter(missing_punch=True)
    elif status == "LATE":
        records = records.filter(is_late_mark=True)
    elif status == "EARLY":
        records = records.filter(is_early_mark=True)
    elif status == "REVIEW":
        records = records.filter(needs_review=True)
    elif status == "WFH":
        records = records.filter(work_from_home=True)
    elif status:
        records = records.filter(status=status)

    if from_date:
        records = records.filter(attendance_date__gte=from_date)

    if to_date:
        records = records.filter(attendance_date__lte=to_date)

    paginator = Paginator(records, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    querystring = request.GET.copy()
    querystring.pop("page", None)
    querystring = querystring.urlencode()

    employees = Employee.objects.filter(is_active=True).order_by("name")

    return render(
        request,
        "app/attendance_list.html",
        {
            "attendance_records": page_obj,
            "page_obj": page_obj,
            "is_paginated": page_obj.has_other_pages(),
            "querystring": querystring,
            "employees": employees,
            "status_choices": Attendance.Status.choices,
            "can_edit_attendance": (
                request.user.is_superuser
                or request.user.has_perm("app.change_attendance")
            ),
        },
    )


@permission_required("app.change_attendance")
def attendance_edit(request, pk):
    record = get_object_or_404(
        Attendance.objects.select_related("employee", "employee__shift_rule"),
        pk=pk,
    )

    if request.method == "POST":
        form = AttendanceEditForm(request.POST, instance=record)

        if form.is_valid():
            record = form.save(commit=False)

            if form.cleaned_data.get("recalculate"):
                values = evaluate_day(
                    employee=record.employee,
                    attendance_date=record.attendance_date,
                    device_status="",
                    in_time=record.in_time,
                    out_time=record.out_time,
                )
                chosen = form.cleaned_data["status"]
                wfh_ticked = form.cleaned_data.get("work_from_home")
                for field, value in values.items():
                    setattr(record, field, value)
                record.work_from_home = values["work_from_home"] or bool(wfh_ticked)
                # HR explicitly chose a non-worked status: respect it.
                if chosen in {"L", "LOP", "H", "WO", "A"} and not (
                    record.in_time or record.out_time
                ):
                    record.status = chosen
            if record.status not in {"P", "HD"}:
                record.work_from_home = False
            record.manual_override = True
            record.needs_review = False  # HR has decided this day
            record.remarks = (
                f"{form.cleaned_data['remarks']} "
                f"(edited by {request.user.get_username()} "
                f"on {timezone.localdate():%d-%m-%Y})"
            )[:255]
            record.save()

            messages.success(request, "Attendance corrected. It will not be overwritten by re-imports.")
            next_url = request.POST.get("next")
            if next_url and is_safe_redirect_url(next_url):
                return redirect(next_url)
            return redirect("app:attendance_list")
    else:
        form = AttendanceEditForm(instance=record)

    return render(
        request,
        "app/attendance_edit.html",
        {
            "form": form,
            "record": record,
            "next": request.GET.get("next", ""),
        },
    )


@permission_required("app.import_attendance")
def attendance_import(request):
    if request.method == "POST":
        form = AttendanceImportForm(request.POST, request.FILES)

        if form.is_valid():
            uploaded_file = form.cleaned_data["file"]

            import_job = AttendanceImport.objects.create(
                file=uploaded_file,
                original_filename=uploaded_file.name,
                uploaded_by=request.user,
                status=AttendanceImport.Status.PROCESSING,
            )

            try:
                result = import_attendance_file(import_job)

                import_job.total_rows = result["total_rows"]
                import_job.imported_rows = result["imported_rows"]
                import_job.skipped_rows = result["skipped_rows"]
                import_job.report_month = result["report_month"]
                import_job.report_year = result["report_year"]
                import_job.error_message = "\n".join(result["details"])
                import_job.status = AttendanceImport.Status.COMPLETED
                import_job.save()
                audit_log(
                    "ACTION", import_job, object_repr=f"Attendance file {import_job.original_filename}",
                    note=(f"Imported attendance ({result['format']}): {result['imported_rows']} new punches, "
                          f"{result['days_built']} days updated, {result['skipped_rows']} skipped"),
                )

                success_message = (
                    f"{result['format']} imported: {result['imported_rows']} new punch(es), "
                    f"{result['days_built']} attendance day(s) updated with the current policy settings."
                )
                if result["skipped_rows"]:
                    success_message += f" {result['skipped_rows']} line(s) skipped or already stored."

                messages.success(request, success_message)
                return redirect("app:attendance_import")

            except Exception as exc:
                logger.exception("Attendance import failed")
                import_job.status = AttendanceImport.Status.FAILED
                import_job.error_message = str(exc)
                import_job.save(update_fields=["status", "error_message"])
                messages.error(request, f"Import failed: {exc}")
    else:
        form = AttendanceImportForm()

    imports = AttendanceImport.objects.all().order_by("-id")[:10]

    return render(
        request,
        "app/attendance_import.html",
        {
            "form": form,
            "imports": imports,
        },
    )


# ---------------------------------------------------------------------
# PAYROLL
# ---------------------------------------------------------------------

def _payroll_filters(source):
    """Read month / year / status / search filters from a dict-like."""

    def as_int(value):
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    month = as_int(source.get("month"))
    if month and not 1 <= month <= 12:
        month = None
    year = as_int(source.get("year"))
    status = (source.get("status") or "").upper()
    if status not in Payroll.Status.values:
        status = ""
    q = (source.get("q") or "").strip()
    return month, year, status, q


def _filtered_payroll(month, year, status, q):
    records = Payroll.objects.select_related("employee")
    if month:
        records = records.filter(month=month)
    if year:
        records = records.filter(year=year)
    if status:
        records = records.filter(status=status)
    if q:
        records = records.filter(
            Q(employee__name__icontains=q) | Q(employee__emp_id__icontains=q)
        )
    return records.order_by("-year", "-month", "employee__name")


def _payroll_back_url(request, anchor=""):
    next_url = request.POST.get("next") or ""
    if not is_safe_redirect_url(next_url) or not next_url.startswith(_url("app:payroll")):
        next_url = _url("app:payroll")
    next_url = next_url.split("#")[0]
    return next_url + (f"#{anchor}" if anchor else "")


@permission_required("app.view_payroll")
def payroll(request):
    month, year, status, q = _payroll_filters(request.GET)

    # First visit: open the latest month that has payroll instead of
    # mixing every month together.
    if not request.GET:
        latest_payroll = Payroll.objects.order_by("-year", "-month").first()
        if latest_payroll:
            month, year = latest_payroll.month, latest_payroll.year

    payroll_records = _filtered_payroll(month, year, status, q)
    # Cards and tabs ignore the status filter so they stay meaningful.
    period_records = _filtered_payroll(month, year, "", q)

    totals = period_records.aggregate(total=Sum("net_salary"))
    status_counts = dict(
        period_records.order_by().values_list("status").annotate(n=Count("id"))
    )

    months = [(number, calendar.month_name[number]) for number in range(1, 13)]
    latest = _latest_attendance_month()

    return render(
        request,
        "app/payroll.html",
        {
            "payroll_records": payroll_records[:1000],
            "shown_count": min(payroll_records.count(), 1000),
            "payroll_count": period_records.count(),
            "generated_payroll": status_counts.get(Payroll.Status.GENERATED, 0),
            "paid_payroll": status_counts.get(Payroll.Status.PAID, 0),
            "draft_payroll": status_counts.get(Payroll.Status.DRAFT, 0),
            "total_net_salary": totals["total"] or 0,
            "months": months,
            "selected_month": month,
            "selected_month_name": (
                f"{calendar.month_name[month]} {year or ''}".strip() if month else ""
            ),
            "selected_year": year,
            "selected_status": status,
            "q": q,
            "generate_month": month or latest.month,
            "generate_year": year or latest.year,
            "can_generate": (
                request.user.is_superuser
                or request.user.has_perm("app.generate_payroll")
            ),
            "can_mark_paid": (
                request.user.is_superuser
                or request.user.has_perm("app.mark_payroll_paid")
            ),
        },
    )


# Old URL name support
payroll_list = payroll


@require_POST
@permission_required("app.generate_payroll")
def payroll_generate(request):
    try:
        month = int(request.POST.get("month"))
        year = int(request.POST.get("year"))
        if not 1 <= month <= 12:
            raise ValueError
    except (TypeError, ValueError):
        messages.error(request, "Choose a valid month and year.")
        return redirect("app:payroll")

    month_start = date(year, month, 1)
    month_end = date(year, month, calendar.monthrange(year, month)[1])

    employees = Employee.objects.select_related("shift_rule").filter(
        joining_date__lte=month_end,
    ).filter(
        Q(exit_date__isnull=True) | Q(exit_date__gte=month_start),
    ).filter(
        Q(is_active=True) | Q(exit_date__gte=month_start),
    )

    policy = HRPolicy.get_solo()
    summary = {"created": 0, "updated": 0, "locked": 0, "skipped": 0}
    errors = []

    for employee in employees:
        try:
            with transaction.atomic():
                _, action = save_payroll(employee, year, month, policy=policy)
            summary[action] += 1
        except (ValidationError, ValueError) as exc:
            errors.append(f"{employee.emp_id}: {exc}")

    messages.success(
        request,
        f"Payroll {calendar.month_name[month]} {year}: "
        f"{summary['created']} created, {summary['updated']} recalculated, "
        f"{summary['locked']} already paid (locked).",
    )
    audit_log(
        "ACTION", None, model_label="app.payroll", object_repr=f"Payroll {calendar.month_name[month]} {year}",
        note=(f"Generated payroll: {summary['created']} created, {summary['updated']} recalculated, "
              f"{summary['locked']} locked"),
    )
    if errors:
        messages.warning(request, "Could not generate: " + "; ".join(errors[:10]))

    return redirect(f"{_url('app:payroll')}?month={month}&year={year}")


@require_POST
@permission_required("app.mark_payroll_paid")
def payroll_mark_paid(request, pk):
    record = get_object_or_404(Payroll.objects.select_related("employee"), pk=pk)
    if record.status != Payroll.Status.GENERATED:
        messages.warning(request, "Only generated payroll can be marked as paid.")
    else:
        record.status = Payroll.Status.PAID
        record.paid_on = timezone.now()
        record.save()
        messages.success(request, f"Payroll for {record.employee.name} ({record.month_name} {record.year}) marked as paid and locked.")
    return redirect(_payroll_back_url(request, f"row-{record.pk}"))


@require_POST
@permission_required("app.mark_payroll_paid")
def payroll_mark_unpaid(request, pk):
    """Undo a wrong 'Paid' click - back to Generated (unlocked)."""
    record = get_object_or_404(Payroll.objects.select_related("employee"), pk=pk)
    if record.status != Payroll.Status.PAID:
        messages.warning(request, "Only paid payroll can be moved back.")
    else:
        record.status = Payroll.Status.GENERATED
        record.paid_on = None
        record.save()
        messages.success(request, f"Payroll for {record.employee.name} ({record.month_name} {record.year}) moved back to Generated.")
    return redirect(_payroll_back_url(request, f"row-{record.pk}"))


@require_POST
@permission_required("app.mark_payroll_paid")
def payroll_mark_paid_bulk(request):
    """Mark several payrolls paid: the ticked rows, or every generated row in the current filter."""
    if request.POST.get("scope") == "filter":
        month, year, _, q = _payroll_filters(request.POST)
        records = _filtered_payroll(month, year, Payroll.Status.GENERATED, q)
    else:
        ids = [int(i) for i in request.POST.getlist("ids") if str(i).isdigit()]
        records = Payroll.objects.filter(pk__in=ids, status=Payroll.Status.GENERATED)

    paid_names = [f"{p.employee.emp_id} {p.month:02d}/{p.year}" for p in records.select_related("employee")[:300]]
    count = records.update(status=Payroll.Status.PAID, paid_on=timezone.now())
    if count:
        audit_log(
            "ACTION", None, model_label="app.payroll", object_repr=f"{count} payroll record(s)",
            note=("Marked paid: " + ", ".join(paid_names))[:500],
        )
        messages.success(request, f"{count} payroll record(s) marked as paid and locked.")
    else:
        messages.warning(request, "Nothing to mark - select rows with status Generated.")
    return redirect(_payroll_back_url(request))


@require_POST
@permission_required("app.generate_payroll")
def payroll_email_slips(request):
    """Email payslips for the filtered month (payroll staff from company mail, contract staff from the other mail)."""
    from app.services.salary_mail import send_salary_slips

    month, year, _, q = _payroll_filters(request.POST)
    if not (month and year):
        messages.error(request, "Choose a month and year first.")
        return redirect(_payroll_back_url(request))

    records = _filtered_payroll(month, year, "", q).filter(
        status__in=[Payroll.Status.GENERATED, Payroll.Status.PAID],
    )
    ids = [int(i) for i in request.POST.getlist("ids") if str(i).isdigit()]
    if request.POST.get("scope") != "filter" and ids:
        records = records.filter(pk__in=ids)

    report = send_salary_slips(
        records.select_related("employee"),
        only_unsent=request.POST.get("only_unsent") == "1",
    )

    label = f"{calendar.month_name[month]} {year}"
    audit_log(
        "ACTION", None, model_label="app.payroll", object_repr=f"Payslips {label}",
        note=f"Emailed payslips: {report['sent']} sent, {len(report['failed'])} failed",
    )
    if report["sent"]:
        messages.success(request, f"{report['sent']} payslip(s) for {label} emailed.")
    if report["skipped"]:
        messages.info(request, f"{report['skipped']} already emailed earlier - skipped.")
    if report["no_email"]:
        messages.warning(
            request,
            f"{len(report['no_email'])} employee(s) have no email address: "
            + ", ".join(report["no_email"][:15]),
        )
    if report["not_configured"]:
        messages.warning(
            request,
            "Email account not set up in Policy Settings (Payslip email) for "
            f"{len(report['not_configured'])} employee(s): " + ", ".join(report["not_configured"][:15]),
        )
    if report["failed"]:
        messages.error(request, "Could not send: " + "; ".join(report["failed"][:5]))
    if not any([report["sent"], report["skipped"], report["no_email"], report["not_configured"], report["failed"]]):
        messages.warning(request, "No generated payroll found for that month.")
    return redirect(_payroll_back_url(request))


def _url(name):
    from django.urls import reverse

    return reverse(name)


# ---------------------------------------------------------------------
# HR RULES
# ---------------------------------------------------------------------

@permission_required("app.view_hrpolicy")
def hr_rules(request):
    from app.forms import LocationRulesFormSet

    policy = HRPolicy.get_solo()
    can_edit = request.user.is_superuser or request.user.has_perm("app.change_hrpolicy")
    locations = Location.objects.order_by("name").prefetch_related("outlet_shift_rules")

    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied("You cannot change HR rules.")

        form = HRPolicyForm(request.POST, instance=policy)
        location_formset = LocationRulesFormSet(request.POST, queryset=locations, prefix="loc")
        if form.is_valid() and location_formset.is_valid():
            from app.services.outlet_shifts import relink_after_change

            policy_changed = list(form.changed_data)
            changed_locations = [
                (lf.instance, list(lf.changed_data)) for lf in location_formset.forms
            ]
            form.save()
            location_formset.save()
            relink_after_change(changed_locations, policy, policy_changed)
            messages.success(
                request,
                "HR rules saved. New imports use them straight away; use the "
                "'Apply to attendance' tab to recalculate days already imported.",
            )
            tab = request.POST.get("tab", "")
            if tab not in FORM_TABS:
                tab = DEFAULT_TAB
            return redirect(f"{_url('app:hr_rules')}?tab={tab}")
    else:
        form = HRPolicyForm(instance=policy)
        location_formset = LocationRulesFormSet(queryset=locations, prefix="loc")

    if not can_edit:
        for field in form.fields.values():
            field.disabled = True
        for sub in location_formset.forms:
            for field in sub.fields.values():
                field.disabled = True

    shops_without_timing = [
        loc for loc in locations
        if loc.location_type == Location.LocationType.OUTLET
        and not (loc.opening_time and loc.closing_time)
    ]

    tabs = build_tabs(form, location_formset, can_edit=can_edit)
    active_tab = pick_tab(request.POST.get("tab") or request.GET.get("tab", ""), tabs)

    return render(
        request,
        "app/hr_rules.html",
        {
            "form": form,
            "tabs": tabs,
            "active_tab": active_tab,
            "can_edit": can_edit,
            "shift_rules": ShiftRule.objects.prefetch_related("outlets", "employees"),
            "policy": policy,
            "location_formset": location_formset,
            "shops_without_timing": shops_without_timing,
            "untyped_locations": [loc for loc in locations if not loc.location_type],
        },
    )


@require_POST
@permission_required("app.change_hrpolicy")
def hr_rules_apply(request):
    from_date = parse_date(request.POST.get("from_date", ""))
    to_date = parse_date(request.POST.get("to_date", ""))

    records = Attendance.objects.all()
    if from_date:
        records = records.filter(attendance_date__gte=from_date)
    if to_date:
        records = records.filter(attendance_date__lte=to_date)

    with transaction.atomic():
        checked, changed = recalculate_attendance(records)
    audit_log(
        "ACTION", None, model_label="app.attendance", object_repr="Apply rules to attendance",
        note=f"Recalculated {checked} records ({from_date or 'start'} to {to_date or 'end'}), {changed} changed",
    )

    messages.success(
        request,
        f"Rules applied to {checked} attendance records; {changed} changed. "
        "Manually corrected records were not touched. Re-generate payroll "
        "for affected months.",
    )
    return redirect(f"{_url('app:hr_rules')}?tab=apply")


@require_POST
@permission_required("app.change_hrpolicy")
def hr_rules_reset(request):
    """Restore the neutral default rules (organisation name and e-mail settings are kept)."""
    policy = HRPolicy.get_solo()
    changed = policy.reset_rules_to_defaults()
    audit_log(
        "ACTION", policy, object_repr="Policy settings",
        note=f"Restored default rules ({len(changed)} setting(s) changed)",
    )
    if changed:
        messages.success(
            request,
            f"{len(changed)} setting(s) restored to the defaults. Use 'Apply rules' to "
            "recalculate past attendance if needed.",
        )
    else:
        messages.info(request, "All rules already have their default values.")
    return redirect("app:hr_rules")


# ---------------------------------------------------------------------
# EMPLOYEES
# ---------------------------------------------------------------------

@admin_hr_required
def employee_list(request):
    """Employees with All / Payroll staff / Contract staff tabs (?roll=ON_ROLL / OFF_ROLL)."""
    from django.db.models import Count, Q as _Q

    roll = request.GET.get("roll", "")
    if roll not in {"ON_ROLL", "OFF_ROLL"}:
        roll = ""

    base = Employee.objects.all()
    counts = base.aggregate(
        all=Count("id"),
        all_active=Count("id", filter=_Q(is_active=True)),
        on=Count("id", filter=_Q(employment_type="ON_ROLL")),
        on_active=Count("id", filter=_Q(employment_type="ON_ROLL", is_active=True)),
        off=Count("id", filter=_Q(employment_type="OFF_ROLL")),
        off_active=Count("id", filter=_Q(employment_type="OFF_ROLL", is_active=True)),
    )

    # Encrypted columns not shown on this page are not loaded (no decrypt cost).
    employees = (
        base.select_related("location", "shift_rule")
        .defer("current_address", "permanent_address", "date_of_birth", "exit_remarks", "emergency_contact_number")
        .order_by("name")
    )
    if roll:
        employees = employees.filter(employment_type=roll)

    no_email = employees.filter(is_active=True, email="").count()

    return render(
        request,
        "app/employee_list.html",
        {
            "employees": employees,
            "roll": roll,
            "counts": counts,
            "no_email": no_email,
            "can_view_payroll": user_can_view_payroll(request.user),
            "can_add_employee": (
                request.user.is_superuser
                or request.user.has_perm("app.add_employee")
            ),
        },
    )


@admin_hr_required
def employee_profile(request, pk):
    employee_obj = get_object_or_404(
        Employee.objects.select_related("location", "shift_rule"),
        pk=pk,
    )

    year, month = _year_month_from_request(request, default=_latest_attendance_month())

    payroll_summary = calculate_payroll(employee_obj, year, month)

    employee_picker = list(
        Employee.objects.values("pk", "name", "emp_id").order_by("name")
    )

    context = {
        "employee": employee_obj,
        "payroll": payroll_summary,
        "year": year,
        "month": month,
        "can_view_payroll": user_can_view_payroll(request.user),
        "can_edit_employee": (
            request.user.is_superuser or request.user.has_perm("app.change_employee")
        ),
        "employee_picker": employee_picker,
        "leave_count": LeaveRequest.objects.filter(employee=employee_obj).count(),
        "payroll_count": Payroll.objects.filter(employee=employee_obj).count(),
        "login_account": EmployeeLogin.objects.filter(employee=employee_obj).first(),
        "status_history": employee_obj.status_logs.select_related("created_by")[:10],
        "salary_history": employee_obj.salary_revisions.order_by("-effective_from")[:12],
        "open_advances": [a for a in employee_obj.advances.filter(is_active=True) if not a.is_cleared],
    }
    return render(request, "app/employee_profile.html", context)


def _salary_slip_response(employee, year, month):
    from app.services.salary_mail import build_slip_pdf

    policy = HRPolicy.get_solo()
    summary = calculate_payroll(employee, year, month, policy=policy)
    # Contract staff get the plain slip (no company details).
    pdf = build_slip_pdf(employee, summary, policy)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="salary_slip_{employee.emp_id}_{year}_{month:02d}.pdf"'
    )
    return response


@permission_required("app.view_payroll")
def salary_slip_download(request, pk):
    employee = get_object_or_404(
        Employee.objects.select_related("location", "shift_rule"),
        pk=pk,
    )
    year, month = _year_month_from_request(request)
    return _salary_slip_response(employee, year, month)


@permission_required("app.import_employees")
def employee_import(request):
    """
    Bulk import employees from Excel file.
    File is automatically deleted after processing.
    """

    if request.method == "POST":
        form = EmployeeImportForm(request.POST, request.FILES)

        if form.is_valid():
            uploaded_file = form.cleaned_data["file"]

            import_job = EmployeeImport.objects.create(
                file=uploaded_file,
                original_filename=uploaded_file.name,
                uploaded_by=request.user,
                status=EmployeeImport.Status.PROCESSING,
            )

            try:
                result = import_employees(import_job)
                imported_rows, skipped_rows = result["imported_rows"], result["skipped_rows"]

                success_message = (
                    f"Import completed. {imported_rows} employees imported. "
                    f"Run 'python manage.py generate_employee_accounts' to create "
                    f"their portal logins."
                )
                if skipped_rows:
                    success_message += f" {skipped_rows} rows skipped."

                messages.success(request, success_message)
                return redirect("app:employee_import")

            except Exception as exc:
                logger.exception("Employee import failed")
                import_job.status = EmployeeImport.Status.FAILED
                import_job.error_message = str(exc)
                import_job.save(update_fields=["status", "error_message"])
                import_job.delete_file()
                messages.error(request, f"Import failed: {exc}")
    else:
        form = EmployeeImportForm()

    imports = EmployeeImport.objects.all().order_by("-id")[:10]

    return render(
        request,
        "app/employee_import.html",
        {
            "form": form,
            "imports": imports,
        },
    )


EMPLOYEE_SORTS = {
    "name": ("Name (A-Z)", ["name"]),
    "-name": ("Name (Z-A)", ["-name"]),
    "-joining_date": ("Newest joiners", ["-joining_date", "name"]),
    "joining_date": ("Longest serving", ["joining_date", "name"]),
    "emp_id": ("Employee ID", ["emp_id"]),
    "location": ("Location", ["location__name", "name"]),
    "designation": ("Designation", ["designation", "name"]),
}


def _filter_employees(request):
    """Shared by the filter page and its Excel export."""
    g = request.GET
    f = {
        "q": g.get("q", "").strip(),
        "loc_type": g.get("loc_type", "").strip(),
        "location": g.get("location", "").strip(),
        "designation": g.get("designation", "").strip(),
        "status": g.get("status", "").strip(),
        "shift": g.get("shift", "").strip(),
        "roll": g.get("roll", "").strip(),
        "joined_from": g.get("joined_from", "").strip(),
        "joined_to": g.get("joined_to", "").strip(),
    }
    sort = g.get("sort", "name")
    if sort not in EMPLOYEE_SORTS:
        sort = "name"

    employees = Employee.objects.select_related("location", "shift_rule")
    if f["q"]:
        query = Q(name__icontains=f["q"]) | Q(emp_id__icontains=f["q"])
        # Mobile numbers are encrypted: a full number is matched via its blind index.
        if len(normalize_phone(f["q"])) >= 10:
            index = phone_index(f["q"])
            query |= Q(mobile_hash=index) | Q(emergency_hash=index)
        employees = employees.filter(query)
    if f["loc_type"] in {"HO", "OUTLET", "FACTORY"}:
        employees = employees.filter(location__location_type=f["loc_type"])
    if f["location"].isdigit():
        employees = employees.filter(location_id=f["location"])
    if f["designation"]:
        employees = employees.filter(designation=f["designation"])
    if f["status"] == "active":
        employees = employees.filter(is_active=True)
    elif f["status"] == "inactive":
        employees = employees.filter(is_active=False)
    if f["shift"].isdigit():
        employees = employees.filter(shift_rule_id=f["shift"])
    # Payroll staff / Contract staff
    if f["roll"] in ("ON_ROLL", "OFF_ROLL"):
        employees = employees.filter(employment_type=f["roll"])
    joined_from, joined_to = parse_date(f["joined_from"] or ""), parse_date(f["joined_to"] or "")
    if joined_from:
        employees = employees.filter(joining_date__gte=joined_from)
    if joined_to:
        employees = employees.filter(joining_date__lte=joined_to)
    return employees.order_by(*EMPLOYEE_SORTS[sort][1]), f, sort


@admin_hr_required
def employee_filters(request):
    """Multi-filter employee search page."""
    employees, f, sort = _filter_employees(request)

    summary = employees.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(is_active=True)),
        inactive=Count("id", filter=Q(is_active=False)),
        on_roll=Count("id", filter=Q(employment_type="ON_ROLL")),
        off_roll=Count("id", filter=Q(employment_type="OFF_ROLL")),
    )

    paginator = Paginator(employees, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    params = request.GET.copy()
    params.pop("page", None)
    querystring = params.urlencode()

    def without(*keys, **extra):
        q = request.GET.copy()
        for k in ("page",) + keys:
            q.pop(k, None)
        for k, v in extra.items():
            q[k] = v
        return "?" + q.urlencode() if q else "?"

    locations = Location.objects.all().order_by("name")
    shifts = ShiftRule.objects.filter(is_active=True).order_by("name")
    loc_names = {str(l.pk): l.name for l in locations}
    shift_names = {str(s.pk): s.name for s in shifts}
    labels = {
        "q": lambda v: f'"{v}"',
        "loc_type": lambda v: {"HO": "Main office", "OUTLET": "Branches", "FACTORY": "Plant"}.get(v),
        "location": lambda v: loc_names.get(v),
        "designation": lambda v: v,
        "status": lambda v: {"active": "Active", "inactive": "Inactive"}.get(v),
        "shift": lambda v: shift_names.get(v),
        "roll": lambda v: {"ON_ROLL": "Payroll staff", "OFF_ROLL": "Contract staff"}.get(v),
        "joined_from": lambda v: f"Joined from {v}",
        "joined_to": lambda v: f"Joined to {v}",
    }
    chips = []
    for key, value in f.items():
        label = labels[key](value) if value else None
        if label:
            chips.append({"label": label, "url": without(key)})

    # Page numbers with gaps: 1 ... 4 5 [6] 7 8 ... 20
    current, last = page_obj.number, paginator.num_pages
    pages = sorted({1, last, *range(max(1, current - 2), min(last, current + 2) + 1)})
    page_links = []
    for n in pages:
        if page_links and n - page_links[-1] > 1:
            page_links.append(None)
        page_links.append(n)

    designation_choices = (
        Employee.objects.exclude(designation="")
        .order_by("designation")
        .values_list("designation", flat=True)
        .distinct()
    )

    context = {
        "employees": page_obj,
        "page_obj": page_obj,
        "is_paginated": page_obj.has_other_pages(),
        "page_links": page_links,
        "querystring": querystring,
        "f": f,
        "sort": sort,
        "sort_choices": [(k, v[0]) for k, v in EMPLOYEE_SORTS.items()],
        "summary": summary,
        "chips": chips,
        "active_filters": len(chips),
        "clear_url": "?" + (f"sort={sort}" if sort != "name" else ""),
        "stat_links": {
            "all": without("status", "roll"),
            "active": without("status", status="active"),
            "inactive": without("status", status="inactive"),
            "on_roll": without("roll", roll="ON_ROLL"),
            "off_roll": without("roll", roll="OFF_ROLL"),
        },
        "loc_type_links": [
            ("", "All", without("loc_type")),
            ("HO", "Main office", without("loc_type", "location", loc_type="HO")),
            ("OUTLET", "Branches", without("loc_type", "location", loc_type="OUTLET")),
            ("FACTORY", "Plant", without("loc_type", "location", loc_type="FACTORY")),
        ],
        "locations": locations,
        "shifts": shifts,
        "designation_choices": designation_choices,
        "total_count": paginator.count,
        "today": timezone.localdate(),
    }
    return render(request, "app/employee_filters.html", context)


@admin_hr_required
def employee_filters_export(request):
    """Excel of exactly the employees shown on the filter page (all pages)."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    employees, _, _ = _filter_employees(request)
    columns = [
        ("Sr. No.", 7), ("Emp ID", 10), ("Name", 26), ("Designation", 22), ("Location", 18),
        ("Location Type", 14), ("Joining Date", 13), ("Shift", 18), ("Roll", 10), ("Status", 10), ("Mobile", 14),
    ]
    wb = Workbook()
    ws = wb.active
    ws.title = "Employees"
    ws.append([c[0] for c in columns])
    for idx, (_, width) in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=idx)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="3D5A45")
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[cell.column_letter].width = width
    ws.freeze_panes = "C2"
    for sr, e in enumerate(employees, start=1):
        ws.append([
            sr, e.emp_id, e.name, e.designation,
            e.location.name if e.location_id else "",
            e.location.get_location_type_display() if e.location_id and e.location.location_type else "",
            e.joining_date, e.shift_rule.name if e.shift_rule_id else "",
            e.get_employment_type_display() if e.employment_type else "",
            "Active" if e.is_active else "Inactive", e.mobile_number,
        ])
    for row in ws.iter_rows(min_row=2):
        row[6].number_format = "DD-MM-YYYY"
    ws.auto_filter.ref = ws.dimensions
    out = BytesIO()
    wb.save(out)
    response = HttpResponse(
        out.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="employees_{timezone.localdate():%Y-%m-%d}.xlsx"'
    return response


def _former_employee_matches(*numbers):
    """Disabled employees with the same mobile / emergency number."""
    hashes = {phone_index(n) for n in numbers if len(normalize_phone(n)) >= 10}
    if not hashes:
        return []
    query = Q(mobile_hash__in=hashes) | Q(emergency_hash__in=hashes)
    return list(
        Employee.objects.filter(is_active=False).filter(query).order_by("-exit_date")[:5]
    )


def _joined_candidate(request):
    """Recruitment candidate passed as ?candidate=<id> (Joined, no employee yet)."""
    from app.models import Candidate

    pk = request.GET.get("candidate", "")
    if not pk.isdigit():
        return None
    return (
        Candidate.objects.select_related("location")
        .filter(pk=int(pk), final_status=Candidate.FinalStatus.JOINED, employee__isnull=True)
        .first()
    )


@permission_required("app.add_employee")
def employee_create(request):
    past_matches = []
    candidate = _joined_candidate(request)
    if request.method == "POST":
        form = EmployeeHRForm(request.POST)

        if form.is_valid():
            past_matches = _former_employee_matches(
                form.cleaned_data.get("mobile_number"),
                form.cleaned_data.get("emergency_contact_number"),
            )
            if past_matches and not request.POST.get("confirm_former_employee"):
                return render(
                    request,
                    "app/employee_form.html",
                    {
                        "form": form,
                        "page_title": "Add Employee",
                        "submit_label": "Create Employee",
                        "past_matches": past_matches,
                        "from_candidate": candidate,
                    },
                )

            with transaction.atomic():
                employee = form.save()
                credentials = create_employee_login(employee)
                if candidate is not None:
                    candidate.employee = employee
                    candidate.save(update_fields=["employee", "updated_at"])

            messages.success(
                request,
                "Employee created. Portal login - "
                f"username: {credentials['username']}, "
                f"temporary password: {credentials['password']} "
                "(shown only once, share it securely).",
            )
            return redirect("app:employee_profile", pk=employee.pk)
    else:
        initial = {}
        if request.GET.get("employment_type") in {"ON_ROLL", "OFF_ROLL"}:
            initial["employment_type"] = request.GET["employment_type"]
        if candidate is not None:
            initial.update({
                "name": candidate.candidate_name,
                "mobile_number": candidate.mobile_number,
                "email": candidate.email,
                "designation": candidate.position,
                "joining_date": candidate.date_of_joining,
                "location": candidate.location_id,
                "ctc_pm": candidate.offered_salary,
            })
            initial = {k: v for k, v in initial.items() if v not in (None, "")}
        form = EmployeeHRForm(initial=initial)

    return render(
        request,
        "app/employee_form.html",
        {
            "form": form,
            "page_title": "Add Employee",
            "submit_label": "Create Employee",
            "from_candidate": candidate,
        },
    )


@permission_required("app.change_employee")
def employee_edit(request, pk):
    employee = get_object_or_404(Employee, pk=pk)

    if request.method == "POST":
        form = EmployeeHRForm(request.POST, instance=employee)

        if form.is_valid():
            with transaction.atomic():
                employee = form.save()
                EmployeeLogin.objects.filter(employee=employee).update(
                    is_enabled=employee.is_active,
                )
            messages.success(request, "Employee details updated successfully.")
            return redirect("app:employee_profile", pk=employee.pk)
    else:
        form = EmployeeHRForm(instance=employee)

    return render(
        request,
        "app/employee_form.html",
        {
            "form": form,
            "employee": employee,
            "page_title": "Edit Employee",
            "submit_label": "Save Changes",
        },
    )


def _set_login_active(employee, active):
    logins = EmployeeLogin.objects.filter(employee=employee)
    logins.update(is_enabled=active)
    for account in logins.select_related("user"):
        account.user.is_active = active
        account.user.save(update_fields=["is_active"])


@permission_required("app.change_employee")
def employee_disable(request, pk):
    """Disable an employee - a reason and remarks are mandatory."""
    employee = get_object_or_404(Employee.objects.select_related("location"), pk=pk)
    if not employee.is_active:
        messages.info(request, f"{employee.name} is already disabled.")
        return redirect("app:employee_profile", pk=employee.pk)

    if request.method == "POST":
        form = EmployeeDisableForm(request.POST, employee=employee)
        if form.is_valid():
            data = form.cleaned_data
            with transaction.atomic():
                employee.is_active = False
                employee.exit_date = data["exit_date"]
                employee.exit_reason = data["reason"]
                employee.exit_remarks = data["remarks"]
                employee.rehire_eligible = data["rehire_eligible"]
                employee.save()
                EmployeeStatusLog.objects.create(
                    employee=employee,
                    action=EmployeeStatusLog.Action.DISABLED,
                    effective_date=data["exit_date"],
                    reason=data["reason"],
                    rehire_eligible=data["rehire_eligible"],
                    remarks=data["remarks"],
                    created_by=request.user,
                )
                _set_login_active(employee, False)

            messages.success(
                request,
                f"{employee.name} disabled - {employee.get_exit_reason_display()} "
                f"(last working day {employee.exit_date:%d %b %Y}). Portal login turned off.",
            )
            return redirect("app:employee_profile", pk=employee.pk)
    else:
        initial = {"exit_date": employee.exit_date or timezone.localdate()}
        form = EmployeeDisableForm(employee=employee, initial=initial)

    return render(
        request,
        "app/employee_status_form.html",
        {
            "form": form,
            "employee": employee,
            "mode": "disable",
            "rehire_defaults": {
                str(k): str(v) for k, v in EXIT_REASON_DEFAULT_REHIRE.items()
            },
            "history": employee.status_logs.select_related("created_by")[:10],
        },
    )


@permission_required("app.change_employee")
def employee_enable(request, pk):
    """Enable / rehire an employee - remarks are mandatory."""
    employee = get_object_or_404(Employee.objects.select_related("location"), pk=pk)
    if employee.is_active:
        messages.info(request, f"{employee.name} is already active.")
        return redirect("app:employee_profile", pk=employee.pk)

    if request.method == "POST":
        form = EmployeeEnableForm(request.POST, employee=employee)
        if form.is_valid():
            data = form.cleaned_data
            rehire = data["mode"] == "REHIRE"
            old_joining = employee.joining_date
            old_exit = employee.exit_date
            remarks = data["remarks"].strip()
            if rehire:
                remarks += (
                    f"\n[Previous service: {old_joining:%d-%m-%Y} to "
                    f"{old_exit:%d-%m-%Y}]" if old_exit else
                    f"\n[Previous joining date: {old_joining:%d-%m-%Y}]"
                )
            with transaction.atomic():
                employee.is_active = True
                employee.exit_date = None
                if rehire:
                    employee.joining_date = data["rejoin_date"]
                employee.save()
                EmployeeStatusLog.objects.create(
                    employee=employee,
                    action=EmployeeStatusLog.Action.ENABLED,
                    effective_date=data["rejoin_date"] if rehire else timezone.localdate(),
                    rehire_eligible=employee.rehire_eligible,
                    remarks=remarks,
                    created_by=request.user,
                )
                _set_login_active(employee, True)

            messages.success(
                request,
                f"{employee.name} {'re-hired from ' + employee.joining_date.strftime('%d %b %Y') if rehire else 'restored'}. "
                "Portal login turned on.",
            )
            return redirect("app:employee_profile", pk=employee.pk)
    else:
        form = EmployeeEnableForm(
            employee=employee,
            initial={"mode": "REHIRE", "rejoin_date": timezone.localdate()},
        )

    return render(
        request,
        "app/employee_status_form.html",
        {
            "form": form,
            "employee": employee,
            "mode": "enable",
            "history": employee.status_logs.select_related("created_by")[:10],
        },
    )


@require_POST
@permission_required("app.change_employeelogin")
def employee_reset_password(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    from app.services.employee_accounts import generate_password

    account = EmployeeLogin.objects.select_related("user").filter(employee=employee).first()
    if account is None:
        credentials = create_employee_login(employee)
        clear_lockout(credentials["username"])
        messages.success(
            request,
            f"Login created - username: {credentials['username']}, "
            f"temporary password: {credentials['password']}",
        )
    else:
        password = generate_password()
        account.user.set_password(password)
        account.user.save(update_fields=["password"])
        clear_lockout(account.user.get_username())
        messages.success(
            request,
            f"Password reset - username: {account.username}, "
            f"temporary password: {password} (shown only once).",
        )
    return redirect("app:employee_profile", pk=employee.pk)


# ---------------------------------------------------------------------
# EMPLOYEE PORTAL
# ---------------------------------------------------------------------

@employee_required
def employee_self_dashboard(request, employee_login=None):
    employee = employee_login.employee
    # Work from home is only for head office (office) staff.
    can_wfh = employee.staff_group == "HO"
    wfh_form = WorkFromHomeForm(employee=employee, prefix="wfh") if can_wfh else None
    leave_form = None

    if request.method == "POST" and request.POST.get("form_type") == "wfh":
        if not can_wfh:
            messages.error(request, "Work from home is only for head office staff.")
            return redirect("app:employee_self_dashboard")
        wfh_form = WorkFromHomeForm(request.POST, employee=employee, prefix="wfh")
        if wfh_form.is_valid():
            wfh = wfh_form.save(commit=False)
            wfh.employee = employee
            wfh.status = WorkFromHome.Status.PENDING
            wfh.source = WorkFromHome.Source.EMPLOYEE
            wfh.save()
            messages.success(request, "Work-from-home request submitted to HR.")
            return redirect("app:employee_self_dashboard")
    elif request.method == "POST":
        leave_form = LeaveApplyForm(request.POST, employee=employee)
        if leave_form.is_valid():
            leave = leave_form.save(commit=False)
            leave.employee = employee
            leave.status = LeaveRequest.Status.PENDING
            leave.save()
            messages.success(request, "Leave request submitted to HR.")
            return redirect("app:employee_self_dashboard")

    if leave_form is None:
        leave_form = LeaveApplyForm(employee=employee)

    year, month = _year_month_from_request(request, default=_latest_attendance_month())
    summary = calculate_payroll(employee, year, month)

    return render(
        request,
        "app/employee_self_dashboard.html",
        {
            "employee": employee,
            "summary": summary,
            "year": year,
            "month": month,
            "leave_form": leave_form,
            "can_wfh": can_wfh,
            "wfh_form": wfh_form,
            "wfh_today": portal_wfh_today(employee) if can_wfh else None,
            "recent_wfh": (
                WorkFromHome.objects.filter(employee=employee)
                .order_by("-applied_on", "-id")[:10]
                if can_wfh else []
            ),
            "recent_attendance": (
                Attendance.objects.filter(employee=employee)
                .order_by("-attendance_date", "-id")[:10]
            ),
            "recent_leaves": (
                LeaveRequest.objects.filter(employee=employee)
                .order_by("-applied_on", "-id")[:10]
            ),
            "recent_payrolls": (
                Payroll.objects.filter(employee=employee)
                .order_by("-year", "-month", "-id")[:6]
            ),
        },
    )


@employee_required
def employee_salary_slip(request, employee_login=None):
    """Employees can download only their own, already generated payslips."""
    year, month = _year_month_from_request(request)
    employee = employee_login.employee

    if not Payroll.objects.filter(
        employee=employee, year=year, month=month,
        status__in=[Payroll.Status.GENERATED, Payroll.Status.PAID],
    ).exists():
        messages.error(request, "Payslip for that month is not released yet.")
        return redirect("app:employee_self_dashboard")

    return _salary_slip_response(employee, year, month)


# ---------------------------------------------------------------------
# AUTH
# ---------------------------------------------------------------------

def is_safe_redirect_url(url):
    """Only allow local paths (prevents open redirects)."""
    if not url:
        return False

    parsed_url = urlparse(url)

    return (
        parsed_url.scheme == ""
        and parsed_url.netloc == ""
        and url.startswith("/")
        and not url.startswith("//")
    )


def _redirect_after_login(request, user):
    next_url = request.POST.get("next") or request.GET.get("next")

    if user_can_access_hr_panel(user):
        if next_url and is_safe_redirect_url(next_url):
            return redirect(next_url)
        return redirect("app:home")

    return redirect("app:employee_self_dashboard")


def employee_login(request):
    """
    Employee portal login. Works for every employee, including HR staff and
    admins who are also employees - but the session then sees ONLY that
    person's own portal (no HR pages), whatever their HR role is.
    """
    if request.user.is_authenticated:
        if in_employee_portal(request) and get_employee_login_profile(request.user) is not None:
            return redirect("app:employee_self_dashboard")
        # Signed in to the HR panel (or an unlinked account): sign out first so
        # the employee login starts a clean, employee-only session.
        logout(request)

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")

        def fail(message):
            messages.error(request, message)
            return render(request, "app/employee_login.html", {"username": username})

        locked = seconds_locked(request, username)
        if locked:
            return fail(lockout_message(locked))

        user = authenticate(request, username=username, password=password)

        if user is None:
            return fail("Invalid employee ID or password.")

        if not user.is_active:
            return fail("This account is disabled.")

        profile = (
            EmployeeLogin.objects.select_related("employee")
            .filter(user_id=user.pk)
            .first()
        )

        if profile is None:
            if user_can_access_hr_panel(user):
                return fail(
                    "This HR account is not linked to an employee profile. "
                    "Please use the HR login."
                )
            return fail("This account is not linked to an employee profile.")

        if not profile.is_enabled:
            return fail("Employee account is disabled.")

        if not profile.employee.is_active:
            return fail("Employee profile is inactive.")

        login(request, user)
        set_login_portal(request, PORTAL_EMPLOYEE)
        return redirect("app:employee_self_dashboard")

    return render(request, "app/employee_login.html")


def employee_logout(request):
    if request.method == "POST":
        logout(request)
        messages.success(request, "You have been logged out.")

    return redirect("app:employee_login")


def login_view(request):
    if request.user.is_authenticated:
        if in_employee_portal(request):
            # Came from the employee portal: ask for the HR login again.
            logout(request)
        elif user_can_access_hr_panel(request.user):
            return redirect("app:home")
        elif get_employee_login_profile(request.user) is not None:
            return redirect("app:employee_self_dashboard")
        else:
            logout(request)

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")

        locked = seconds_locked(request, username)
        if locked:
            messages.error(request, lockout_message(locked))
            return render(request, "app/login.html")

        user = authenticate(request, username=username, password=password)

        if user is None:
            messages.error(request, "Invalid username or password.")
            return render(request, "app/login.html")

        if not user.is_active:
            messages.error(request, "This account has been disabled.")
            return render(request, "app/login.html")

        if not user_can_access_hr_panel(user):
            if get_employee_login_profile(user) is not None:
                messages.error(request, "Employees please use the employee login.")
                return redirect("app:employee_login")

            messages.error(
                request,
                "You do not have HR access. Ask the administrator to add you "
                "to the HR Manager / HR Executive / HR Analyst group.",
            )
            return render(request, "app/login.html")

        login(request, user)
        set_login_portal(request, PORTAL_HR)
        return _redirect_after_login(request, user)

    return render(request, "app/login.html")


def logout_view(request):
    target = "app:employee_login" if in_employee_portal(request) else "app:login"
    if request.method == "POST":
        logout(request)
        messages.success(request, "You have been logged out successfully.")

    return redirect(target)
