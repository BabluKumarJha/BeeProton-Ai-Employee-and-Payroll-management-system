"""Bonus forecast page (HR panel, needs payroll view permission)."""

import calendar
import io
from datetime import date
from decimal import Decimal

from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from app.models import Employee, HRPolicy, Location
from app.permission import permission_required
from app.templatetags.hrm_format import inr
from app.services.bonus_forecast import (
    STATUS_ELIGIBLE,
    STATUS_LATER,
    STATUS_LEAVING,
    STATUS_NO_PAYOUT,
    STATUS_SOON,
    build_forecast,
    default_forecast_month,
    monthly_outlook,
)

STATUS_LABELS = {
    STATUS_ELIGIBLE: "Gets bonus",
    STATUS_SOON: "Eligible soon",
    STATUS_LATER: "Not yet eligible",
    STATUS_NO_PAYOUT: "Eligible - paid in another month",
    STATUS_LEAVING: "Leaving / left",
}


def _forecast_context(request):
    policy = HRPolicy.get_solo()
    today = timezone.localdate()
    def_year, def_month = default_forecast_month(policy, today)

    def as_int(name, default, lo, hi):
        try:
            value = int(request.GET.get(name) or default)
        except (TypeError, ValueError):
            return default
        return value if lo <= value <= hi else default

    year = as_int("year", def_year, 2000, 2100)
    month = as_int("month", def_month, 1, 12)
    location = request.GET.get("location", "")
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")

    employees = Employee.objects.select_related("location").filter(
        Q(is_active=True) | Q(exit_date__gte=date(year, month, 1))
    )
    if location.isdigit():
        employees = employees.filter(location_id=int(location))
    if q:
        employees = employees.filter(Q(name__icontains=q) | Q(emp_id__icontains=q))
    employees = list(employees)

    rows = build_forecast(employees, policy, year, month, today)
    counts = {key: 0 for key in STATUS_LABELS}
    for r in rows:
        counts[r["status"]] += 1
    eligible_total = sum((r["amount"] for r in rows if r["status"] == STATUS_ELIGIBLE), Decimal("0"))
    soon_total = sum((r["yearly_amount"] for r in rows if r["status"] == STATUS_SOON), Decimal("0"))

    shown = [r for r in rows if not status or r["status"] == status]
    for r in shown:
        r["status_label"] = STATUS_LABELS[r["status"]]
        # Amounts are formatted here (Indian grouping) so the template needs
        # no custom tag library.
        r["amount_inr"] = inr(r["amount"], 2)
        if r["next_payout"]:
            r["next_payout"]["amount_inr"] = inr(r["next_payout"]["amount"])

    outlook = monthly_outlook(employees, policy, today.year, today.month, 12)
    for o in outlook:
        o["total_inr"] = inr(o["total"])

    return {
        "policy": policy,
        "today": today,
        "year": year,
        "month": month,
        "month_name": calendar.month_name[month],
        "months": [(i, calendar.month_name[i]) for i in range(1, 13)],
        "years": list(range(today.year - 1, today.year + 4)),
        "locations": Location.objects.all(),
        "location": location,
        "q": q,
        "status": status,
        "rows": shown,
        "all_count": len(rows),
        "counts": counts,
        "labels": STATUS_LABELS,
        "eligible_total": eligible_total,
        "eligible_total_inr": inr(eligible_total),
        "soon_total": soon_total,
        "soon_total_inr": inr(soon_total),
        "outlook": outlook,
        "is_fixed_month": policy.bonus_payout == HRPolicy.BonusPayout.FIXED_MONTH,
        "payout_month_name": calendar.month_name[policy.bonus_payout_month],
    }


@permission_required("app.view_payroll")
def bonus_forecast(request):
    context = _forecast_context(request)
    context["query_string"] = request.GET.urlencode()
    return render(request, "app/bonus_forecast.html", context)


@permission_required("app.view_payroll")
def bonus_forecast_export(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    ctx = _forecast_context(request)
    wb = Workbook()
    ws = wb.active
    ws.title = f"Bonus {ctx['month_name'][:3]} {ctx['year']}"
    headers = [
        "Employee ID", "Name", "Designation", "Location", "Joining date",
        "Service at payout", "Eligible from", "Status", f"Bonus {ctx['month_name']} {ctx['year']} (Rs.)",
        "Yearly bonus (Rs.)", "Amount source", "Next payout",
    ]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="3D5A45")
    for r in ctx["rows"]:
        e = r["employee"]
        ws.append([
            e.emp_id, e.name, e.designation, str(e.location or ""), e.joining_date,
            r["service"], r["eligible_from"], r["status_label"], float(r["amount"]),
            float(r["yearly_amount"]), "Manual (employee)" if r["manual_amount"] else "Auto (months of CTC)",
            f"{r['next_payout']['label']} - Rs. {r['next_payout']['amount']}" if r["next_payout"] else "",
        ])
    for row in ws.iter_rows(min_row=2):
        row[4].number_format = "DD-MM-YYYY"
        row[6].number_format = "DD-MM-YYYY"
        row[8].number_format = "#,##0.00"
        row[9].number_format = "#,##0.00"
    ws.append([])
    ws.append(["", "Total for selected month", "", "", "", "", "", "", float(ctx["eligible_total"])])
    ws.cell(row=ws.max_row, column=2).font = Font(bold=True)
    for col, width in zip("ABCDEFGHIJKL", (12, 28, 18, 18, 13, 16, 13, 30, 20, 18, 22, 24)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "C2"

    out = io.BytesIO()
    wb.save(out)
    response = HttpResponse(
        out.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="bonus_forecast_{ctx["year"]}_{ctx["month"]:02d}.xlsx"'
    )
    return response
