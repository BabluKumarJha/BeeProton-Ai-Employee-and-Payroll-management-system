"""
Bonus forecast - who will get a bonus, when, and how much.

Uses exactly the same rule as payroll (services/payroll._bonus_for_month),
so the forecast always matches what Generate Payroll will pay:

* eligible from   = joining date + Policy Settings "bonus eligibility months"
* yearly amount   = employee's yearly bonus field, or months-of-CTC x
                    average CTC of the 12 months before the payout month
* paid            = in the fixed payout month / anniversary month / monthly,
                    as set in Policy Settings.
"""

import calendar
from datetime import date
from decimal import Decimal

from dateutil.relativedelta import relativedelta

from app.services.payroll import _bonus_for_month, bonus_base, money

STATUS_ELIGIBLE = "eligible"          # paid in the selected month
STATUS_SOON = "soon"                  # not yet, becomes eligible within 3 months after it
STATUS_LATER = "later"                # not yet, more than 3 months away
STATUS_NO_PAYOUT = "no_payout"        # eligible but nothing paid in this month (other payout month)
STATUS_LEAVING = "leaving"            # exit date before the selected month

SOON_MONTHS = 3
HORIZON_MONTHS = 36


def month_end(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])


def add_months(year, month, n):
    d = date(year, month, 1) + relativedelta(months=n)
    return d.year, d.month


def default_forecast_month(policy, today):
    """Next payout month for 'fixed month' mode, otherwise the current month."""
    from app.models import HRPolicy

    if policy.bonus_payout == HRPolicy.BonusPayout.FIXED_MONTH:
        year = today.year if today.month <= policy.bonus_payout_month else today.year + 1
        return year, policy.bonus_payout_month
    return today.year, today.month


def yearly_bonus_amount(employee, policy, year=None, month=None):
    """Manual yearly bonus, else average CTC of the 12 months before (year, month)."""
    if year is None or month is None:
        today = date.today()
        year, month = today.year, today.month
    return money(bonus_base(employee, year, month, policy))


def _service_text(start, end):
    if not start or end < start:
        return "-"
    rd = relativedelta(end, start)
    parts = []
    if rd.years:
        parts.append(f"{rd.years} yr")
    parts.append(f"{rd.months} mo")
    return " ".join(parts)


def _next_payout(employee, policy, from_year, from_month, horizon=HORIZON_MONTHS):
    """First month (>= from) in which this employee receives a bonus."""
    for i in range(horizon):
        y, m = add_months(from_year, from_month, i)
        if employee.exit_date and employee.exit_date < date(y, m, 1):
            return None
        amount, _ = _bonus_for_month(employee, y, m, policy)
        if amount > 0:
            return {"year": y, "month": m, "label": f"{calendar.month_abbr[m]} {y}", "amount": amount}
    return None


def build_forecast(employees, policy, year, month, today):
    """One row per employee for the selected bonus month."""
    selected_end = month_end(year, month)
    soon_limit = month_end(*add_months(year, month, SOON_MONTHS))
    rows = []

    for emp in employees:
        if not emp.joining_date:
            continue
        eligible_from = emp.joining_date + relativedelta(months=policy.bonus_eligibility_months)
        amount, eligible = _bonus_for_month(emp, year, month, policy)
        leaving = bool(emp.exit_date and emp.exit_date < date(year, month, 1))

        if leaving:
            status = STATUS_LEAVING
            amount = Decimal("0")
        elif amount > 0:
            status = STATUS_ELIGIBLE
        elif eligible:
            status = STATUS_NO_PAYOUT
        elif eligible_from <= soon_limit:
            status = STATUS_SOON
        else:
            status = STATUS_LATER

        next_payout = None
        if status != STATUS_ELIGIBLE and not leaving:
            ny, nm = add_months(year, month, 1)
            next_payout = _next_payout(emp, policy, ny, nm)

        days_short = (eligible_from - selected_end).days if not eligible else 0
        rows.append({
            "employee": emp,
            "eligible_from": eligible_from,
            "service": _service_text(emp.joining_date, selected_end),
            "status": status,
            "amount": amount,
            "yearly_amount": yearly_bonus_amount(emp, policy, year, month),
            "manual_amount": bool(emp.yearly_bonus and emp.yearly_bonus > 0),
            "days_short": days_short,
            "days_from_today": (eligible_from - today).days,
            "next_payout": next_payout,
            "eligible_today": today >= eligible_from,
        })

    order = {STATUS_ELIGIBLE: 0, STATUS_SOON: 1, STATUS_NO_PAYOUT: 2, STATUS_LATER: 3, STATUS_LEAVING: 4}
    rows.sort(key=lambda r: (order[r["status"]], r["eligible_from"], r["employee"].name))
    return rows


def monthly_outlook(employees, policy, from_year, from_month, months=12):
    """Bonus cost per month for the next N months (for budgeting)."""
    out = []
    for i in range(months):
        y, m = add_months(from_year, from_month, i)
        count, total = 0, Decimal("0")
        first_day = date(y, m, 1)
        for emp in employees:
            if emp.exit_date and emp.exit_date < first_day:
                continue
            amount, _ = _bonus_for_month(emp, y, m, policy)
            if amount > 0:
                count += 1
                total += amount
        out.append({"year": y, "month": m, "label": f"{calendar.month_abbr[m]} {y}",
                    "count": count, "total": money(total)})
    peak = max((o["total"] for o in out), default=Decimal("0")) or Decimal("1")
    for o in out:
        o["pct"] = int(o["total"] / peak * 100) if o["total"] else 0
    return out
