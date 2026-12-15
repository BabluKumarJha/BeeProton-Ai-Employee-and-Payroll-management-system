"""
Attendance calendar - the data behind the people x days month grid.

build_month_grid() turns Attendance rows and raw punches for one month into
rows of cells (status class, short label and the details shown in the
day pop-up). The view only reads request parameters, paginates and renders.
"""

import calendar as pycalendar
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

# status -> (css class, short label shown in the calendar cell)
CELL_STYLE = {
    "P": ("st-p", "P"), "HD": ("st-hd", "½"), "A": ("st-a", "A"), "L": ("st-l", "L"),
    "LOP": ("st-lop", "LP"), "WO": ("st-wo", "WO"), "H": ("st-h", "H"), "WOP": ("st-wop", "W+"),
}


def month_from_params(params):
    """?year=&month= -> (year, month); anything invalid -> this month."""
    today = timezone.localdate()
    try:
        year = int(params.get("year") or today.year)
        month = int(params.get("month") or today.month)
    except (TypeError, ValueError):
        return today.year, today.month
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        return today.year, today.month
    return year, month


def month_bounds(year, month):
    first = date(year, month, 1)
    return first, date(year, month, pycalendar.monthrange(year, month)[1])


def month_people(year, month, query="", location_id=""):
    """People employed at any time in the month, optionally filtered."""
    from app.models import Employee

    first, last = month_bounds(year, month)
    people = (
        Employee.objects.select_related("location")
        .filter(joining_date__lte=last)
        .filter(Q(exit_date__isnull=True) | Q(exit_date__gte=first))
        .order_by("name")
    )
    if query:
        people = people.filter(Q(name__icontains=query) | Q(emp_id__icontains=query))
    if str(location_id).isdigit():
        people = people.filter(location_id=int(location_id))
    return people


def _punches_by_day(employee_ids, first, last):
    from app.models import PunchLog

    tz = timezone.get_current_timezone()
    punches = defaultdict(list)
    rows = PunchLog.objects.filter(
        employee_id__in=employee_ids,
        punch_time__gte=timezone.make_aware(datetime.combine(first, time.min), tz),
        punch_time__lt=timezone.make_aware(datetime.combine(last + timedelta(days=1), time.min), tz),
    ).order_by("punch_time").values("employee_id", "punch_time", "direction")
    for p in rows:
        local = timezone.localtime(p["punch_time"])
        label = f"{local:%H:%M}" + (f" {p['direction']}" if p["direction"] else "")
        punches[(p["employee_id"], local.date())].append(label)
    return punches


def _flags(rec):
    flags = []
    if rec.is_late_mark:
        flags.append(f"Late {rec.late_minutes} min")
    if rec.is_early_mark:
        flags.append(f"Left early {rec.early_leave_minutes} min")
    if rec.missing_punch:
        flags.append("Missing punch")
    if rec.work_from_home:
        flags.append("Remote work")
    if rec.manual_override:
        flags.append("Corrected by HR")
    if rec.needs_review:
        flags.append("Needs review")
    return ", ".join(flags)


def build_month_grid(year, month, people, can_edit=False):
    """
    people: list of Employee for the page. Returns the template context:
    rows, days, month_start, prev_month, next_month, is_current_month,
    today, legend.
    """
    from app.models import Attendance

    first, last = month_bounds(year, month)
    today = timezone.localdate()
    ids = [e.pk for e in people]
    records = {
        (a.employee_id, a.attendance_date): a
        for a in Attendance.objects.filter(employee_id__in=ids, attendance_date__range=(first, last))
    }
    punches = _punches_by_day(ids, first, last)
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    labels = dict(Attendance.Status.choices)

    rows = []
    for emp in people:
        cells, totals = [], defaultdict(int)
        for day in days:
            rec = records.get((emp.pk, day))
            day_punches = punches.get((emp.pk, day), [])
            cell = {"day": day, "weekend": day.weekday() == 6, "punches": " · ".join(day_punches)}
            if day < emp.joining_date or (emp.exit_date and day > emp.exit_date):
                cell.update(css="st-out", text="")
            elif rec is None:
                if day_punches:
                    cell.update(css="st-pending", text="•")
                else:
                    cell.update(css="st-none" if day <= today else "st-future", text="")
            else:
                css, text = CELL_STYLE.get(rec.status, ("st-none", rec.status))
                totals[rec.status] += 1
                if rec.is_late_mark or rec.is_early_mark:
                    totals["marks"] += 1
                cell.update(
                    css=css, text=text, rec=rec,
                    label=labels.get(rec.status, rec.status),
                    in_time=f"{rec.in_time:%H:%M}" if rec.in_time else "",
                    out_time=f"{rec.out_time:%H:%M}" if rec.out_time else "",
                    hours=rec.duration_hours or "",
                    flags=_flags(rec),
                    alert=bool(rec.missing_punch or rec.needs_review),
                    mark=bool(rec.is_late_mark or rec.is_early_mark),
                    remarks=rec.remarks or "",
                    edit_url=reverse("app:attendance_edit", args=[rec.pk]) if can_edit else "",
                )
            cells.append(cell)
        rows.append({
            "employee": emp,
            "cells": cells,
            "present": totals["P"] + totals["WOP"] + totals["HD"] * 0.5,
            "absent": totals["A"] + totals["LOP"],
            "leave": totals["L"],
            "off": totals["WO"] + totals["H"],
            "marks": totals["marks"],
        })

    return {
        "rows": rows,
        "days": days,
        "month_start": first,
        "prev_month": first - timedelta(days=1),
        "next_month": last + timedelta(days=1),
        "is_current_month": (year, month) == (today.year, today.month),
        "today": today,
        "legend": [
            (code, CELL_STYLE[code][0], CELL_STYLE[code][1], label)
            for code, label in Attendance.Status.choices if code in CELL_STYLE
        ],
    }
