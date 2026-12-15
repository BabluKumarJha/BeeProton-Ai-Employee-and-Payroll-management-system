"""
Advances & loans.

HR records a salary advance or a loan; Generate Payroll deducts the monthly
instalment automatically (never more than the balance or the salary).
"""

from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from app.forms import EmployeeAdvanceForm
from app.models import AdvanceRecovery, EmployeeAdvance
from app.permission import permission_required


def _can(user, perm):
    return user.is_superuser or user.has_perm(perm)


@permission_required("app.view_employeeadvance")
def advance_list(request):
    can_add = _can(request.user, "app.add_employeeadvance")
    can_change = _can(request.user, "app.change_employeeadvance")

    if request.method == "POST":
        if not can_add:
            raise PermissionDenied("You cannot add advances / loans.")
        form = EmployeeAdvanceForm(request.POST)
        if form.is_valid():
            advance = form.save(commit=False)
            advance.created_by = request.user
            advance.save()
            messages.success(
                request,
                f"{advance.get_kind_display()} of Rs. {advance.amount:,.2f} recorded for "
                f"{advance.employee.name}. Rs. {advance.installment:,.2f} will be deducted from "
                f"{advance.recover_from:%B %Y} salary onwards.",
            )
            return redirect("app:advance_list")
    else:
        today = timezone.localdate()
        form = EmployeeAdvanceForm(initial={
            "given_on": today,
            "recover_from": today.strftime("%Y-%m"),
            "kind": EmployeeAdvance.Kind.ADVANCE,
        })

    status = request.GET.get("status", "open")
    q = (request.GET.get("q") or "").strip()

    advances = (
        EmployeeAdvance.objects.select_related("employee", "created_by")
        .annotate(recovered_total=Sum("recoveries__amount"))
        .order_by("-given_on", "-id")
    )
    if q:
        advances = advances.filter(Q(employee__name__icontains=q) | Q(employee__emp_id__icontains=q))

    rows = []
    totals = {"amount": Decimal("0"), "recovered": Decimal("0"), "outstanding": Decimal("0")}
    for adv in advances:
        recovered = adv.recovered_total or Decimal("0")
        outstanding = max(Decimal("0"), adv.amount - recovered)
        is_open = outstanding > 0 and adv.is_active
        if status == "open" and not is_open:
            continue
        if status == "cleared" and outstanding > 0:
            continue
        if status == "stopped" and (adv.is_active or outstanding <= 0):
            continue
        rows.append({"adv": adv, "recovered": recovered, "outstanding": outstanding, "is_open": is_open})
        totals["amount"] += adv.amount
        totals["recovered"] += recovered
        totals["outstanding"] += outstanding

    return render(request, "app/advances.html", {
        "form": form,
        "rows": rows,
        "totals": totals,
        "status": status,
        "q": q,
        "can_add": can_add,
        "can_change": can_change,
        "recent_recoveries": AdvanceRecovery.objects.select_related("advance__employee")
        .order_by("-year", "-month", "-id")[:15],
    })


@require_POST
@permission_required("app.change_employeeadvance")
def advance_toggle(request, pk):
    advance = get_object_or_404(EmployeeAdvance.objects.select_related("employee"), pk=pk)
    advance.is_active = not advance.is_active
    advance.save()
    if advance.is_active:
        messages.success(request, f"Recovery restarted for {advance.employee.name}.")
    else:
        messages.success(
            request,
            f"Recovery stopped for {advance.employee.name}. Already deducted amounts stay recorded.",
        )
    return redirect("app:advance_list")
