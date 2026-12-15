"""
Open positions (job openings) - part of the recruitment tracker.

* List      - open / on hold / closed / cancelled, with who closed each one and when
* Detail    - vacancies filled, linked candidates, hires (agency + joining date)
* Add/Edit  - one opening
* Close     - filled (by which agency / candidate, on which date) or cancelled
* Re-open   - back to open
* Export    - Excel
"""

from datetime import datetime
from io import BytesIO

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from app.forms import CloseOpeningForm, JobOpeningForm
from app.models import Candidate, JobOpening, Location, RecruitmentAgency
from app.permission import permission_required

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ST = JobOpening.Status
FINAL = Candidate.FinalStatus


def _can(user, perm):
    return user.is_superuser or user.has_perm(f"app.{perm}")


def _parse_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date() if value else None
    except ValueError:
        return None


def _safe_back(request):
    back = request.POST.get("back") or request.GET.get("back") or ""
    base = reverse("app:opening_list")
    return back if back.startswith(base) else base


def _annotated(qs):
    return qs.select_related("location", "closed_by_agency", "closed_by_candidate").annotate(
        filled=Count("candidates", filter=Q(candidates__final_status=FINAL.JOINED), distinct=True),
        in_pipeline=Count("candidates", filter=Q(candidates__final_status=FINAL.IN_PROCESS), distinct=True),
        total_candidates=Count("candidates", distinct=True),
    )


# ---------------------------------------------------------------------
# List / export
# ---------------------------------------------------------------------

STATUS_TABS = [
    ("active", "Open now"),
    ("OPEN", "Open"),
    ("ON_HOLD", "On hold"),
    ("CLOSED", "Closed"),
    ("CANCELLED", "Cancelled"),
    ("all", "All"),
]


def _filtered_openings(request):
    g = request.GET
    f = {
        "status": g.get("status", "active").strip() or "active",
        "q": g.get("q", "").strip(),
        "location": g.get("location", "").strip(),
        "closed_by": g.get("closed_by", "").strip(),
        "priority": g.get("priority", "").strip(),
        "date_from": g.get("date_from", "").strip(),
        "date_to": g.get("date_to", "").strip(),
    }
    qs = JobOpening.objects.all()

    if f["status"] == "active":
        qs = qs.filter(status__in=[ST.OPEN, ST.ON_HOLD])
    elif f["status"] in ST.values:
        qs = qs.filter(status=f["status"])
    if f["q"]:
        qs = qs.filter(Q(title__icontains=f["q"]) | Q(description__icontains=f["q"]) | Q(close_remarks__icontains=f["q"]))
    if f["location"].isdigit():
        qs = qs.filter(location_id=int(f["location"]))
    if f["priority"] in JobOpening.Priority.values:
        qs = qs.filter(priority=f["priority"])
    if f["closed_by"] == "direct":
        qs = qs.filter(status=ST.CLOSED, closed_by_agency__isnull=True)
    elif f["closed_by"].isdigit():
        qs = qs.filter(closed_by_agency_id=int(f["closed_by"]))

    # Date range: closing date for closed / cancelled, otherwise opening date.
    date_field = "closed_on" if f["status"] in (ST.CLOSED, ST.CANCELLED) or f["closed_by"] else "opened_on"
    date_from, date_to = _parse_date(f["date_from"]), _parse_date(f["date_to"])
    if date_from:
        qs = qs.filter(**{f"{date_field}__gte": date_from})
    if date_to:
        qs = qs.filter(**{f"{date_field}__lte": date_to})
    f["date_field"] = "Closed" if date_field == "closed_on" else "Opened"

    order = ["-closed_on", "-id"] if f["status"] in (ST.CLOSED, ST.CANCELLED) else ["status", "-opened_on", "-id"]
    # Open first, then on hold; High priority first.
    if f["status"] in ("active", "OPEN", "ON_HOLD", "all"):
        from django.db.models import Case, IntegerField, Value, When
        qs = qs.annotate(
            _st=Case(When(status=ST.OPEN, then=Value(0)), When(status=ST.ON_HOLD, then=Value(1)),
                     When(status=ST.CLOSED, then=Value(2)), default=Value(3), output_field=IntegerField()),
            _pr=Case(When(priority="HIGH", then=Value(0)), When(priority="MEDIUM", then=Value(1)),
                     default=Value(2), output_field=IntegerField()),
        )
        order = ["_st", "_pr", "-opened_on", "-id"]
    return _annotated(qs).order_by(*order), f


def _closed_by_summary():
    """How many positions each agency has closed (all time)."""
    rows = (
        JobOpening.objects.filter(status=ST.CLOSED)
        .values("closed_by_agency_id", "closed_by_agency__name")
        .annotate(closed=Count("id"))
        .order_by("-closed")
    )
    out = []
    for r in rows:
        out.append({
            "id": r["closed_by_agency_id"],
            "name": r["closed_by_agency__name"] or "Direct / walk-in",
            "closed": r["closed"],
        })
    return out


@permission_required("app.view_jobopening")
def opening_list(request):
    qs, f = _filtered_openings(request)
    today = timezone.localdate()
    month_start = today.replace(day=1)

    all_open = _annotated(JobOpening.objects.filter(status=ST.OPEN))
    vacancies_left = sum(o.remaining for o in all_open)
    closed_this_month = JobOpening.objects.filter(status=ST.CLOSED, closed_on__gte=month_start).count()
    closed = JobOpening.objects.filter(status=ST.CLOSED, closed_on__isnull=False).only("opened_on", "closed_on")
    days = [(o.closed_on - o.opened_on).days for o in closed if o.opened_on]
    avg_days = round(sum(days) / len(days)) if days else None

    counts = dict(JobOpening.objects.values_list("status").annotate(n=Count("id")))
    tab_counts = {
        "active": counts.get(ST.OPEN, 0) + counts.get(ST.ON_HOLD, 0),
        "OPEN": counts.get(ST.OPEN, 0), "ON_HOLD": counts.get(ST.ON_HOLD, 0),
        "CLOSED": counts.get(ST.CLOSED, 0), "CANCELLED": counts.get(ST.CANCELLED, 0),
        "all": sum(counts.values()),
    }

    paginator = Paginator(qs, 50)
    page_obj = paginator.get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    tab_params = params.copy()
    tab_params.pop("status", None)

    return render(request, "app/openings_list.html", {
        "openings": page_obj.object_list,
        "page_obj": page_obj,
        "sr_start": page_obj.start_index() - 1 if paginator.count else 0,
        "f": f,
        "tabs": [(k, label, tab_counts.get(k, 0)) for k, label in STATUS_TABS],
        "tab_query": tab_params.urlencode(),
        "querystring": params.urlencode(),
        "stats": {
            "open": counts.get(ST.OPEN, 0),
            "vacancies_left": vacancies_left,
            "on_hold": counts.get(ST.ON_HOLD, 0),
            "closed_month": closed_this_month,
            "avg_days": avg_days,
        },
        "closed_summary": _closed_by_summary(),
        "locations": Location.objects.order_by("name"),
        "agencies": RecruitmentAgency.objects.order_by("-is_active", "name"),
        "priorities": JobOpening.Priority.choices,
        "active_filters": sum(1 for k in ("q", "location", "closed_by", "priority", "date_from", "date_to") if f[k]),
        "today": today,
        "can_add": _can(request.user, "add_jobopening"),
        "can_change": _can(request.user, "change_jobopening"),
    })


EXPORT_COLUMNS = [
    ("Sr. No.", 7), ("Position", 24), ("Location", 16), ("Vacancies", 10), ("Filled", 8),
    ("Priority", 10), ("Employment", 11), ("Budget From", 12), ("Budget Up To", 12),
    ("Opened On", 12), ("Target Date", 12), ("Status", 15), ("Closed On", 12),
    ("Closed By (Agency)", 24), ("Hired Candidate", 22), ("Days Open / To Close", 12),
    ("Candidates", 11), ("Remarks", 36),
]


@permission_required("app.view_jobopening")
def opening_export(request):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    qs, _ = _filtered_openings(request)
    wb = Workbook()
    ws = wb.active
    ws.title = "Open Positions"
    ws.append([c[0] for c in EXPORT_COLUMNS])
    for i, (_, width) in enumerate(EXPORT_COLUMNS, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="3D5A45")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[cell.column_letter].width = width
    ws.freeze_panes = "C2"
    num = lambda v: float(v) if v is not None else None  # noqa: E731
    for sr, o in enumerate(qs, start=1):
        ws.append([
            sr, o.title, o.location.name if o.location_id else "", o.vacancies, o.filled,
            o.get_priority_display(), o.get_employment_type_display(),
            num(o.salary_min), num(o.salary_max), o.opened_on, o.target_date,
            o.get_status_display(), o.closed_on, o.closed_by_name,
            o.closed_by_candidate.candidate_name if o.closed_by_candidate_id else "",
            o.days_open, o.total_candidates, o.close_remarks,
        ])
    for row in ws.iter_rows(min_row=2):
        for idx in (9, 10, 12):
            row[idx].number_format = "DD-MM-YYYY"
        for idx in (7, 8):
            row[idx].number_format = "#,##0"
    ws.auto_filter.ref = ws.dimensions
    out = BytesIO()
    wb.save(out)
    response = HttpResponse(out.getvalue(), content_type=XLSX)
    response["Content-Disposition"] = f'attachment; filename="open_positions_{timezone.localdate():%Y-%m-%d}.xlsx"'
    return response


# ---------------------------------------------------------------------
# Detail / add / edit
# ---------------------------------------------------------------------

@permission_required("app.view_jobopening")
def opening_detail(request, pk):
    opening = get_object_or_404(_annotated(JobOpening.objects.all()), pk=pk)
    candidates = (
        opening.candidates.select_related("agency", "employee")
        .order_by("final_status", "-received_on", "-id")
    )
    hires = [c for c in candidates if c.final_status == FINAL.JOINED]
    hires.sort(key=lambda c: (c.date_of_joining or timezone.localdate(), c.pk))
    by_agency = {}
    for c in candidates:
        row = by_agency.setdefault(c.source_name, {"name": c.source_name, "profiles": 0, "joined": 0})
        row["profiles"] += 1
        row["joined"] += c.final_status == FINAL.JOINED
    return render(request, "app/opening_detail.html", {
        "o": opening,
        "candidates": candidates,
        "hires": hires,
        "by_agency": sorted(by_agency.values(), key=lambda r: (-r["joined"], -r["profiles"])),
        "fill_pct": min(round(opening.filled * 100 / opening.vacancies), 100) if opening.vacancies else 0,
        "agencies": opening.assigned_agencies.all(),
        "back": _safe_back(request),
        "today": timezone.localdate(),
        "can_change": _can(request.user, "change_jobopening"),
        "can_delete": _can(request.user, "delete_jobopening"),
        "can_add_candidate": _can(request.user, "add_candidate"),
    })


def _form_page(request, form, opening=None):
    return render(request, "app/opening_form.html", {
        "form": form,
        "o": opening,
        "back": _safe_back(request),
        "positions": sorted(
            set(JobOpening.objects.values_list("title", flat=True))
            | set(Candidate.objects.values_list("position", flat=True))
        ),
    })


@permission_required("app.add_jobopening")
def opening_add(request):
    if request.method == "POST":
        form = JobOpeningForm(request.POST)
        if form.is_valid():
            opening = form.save(commit=False)
            opening.created_by = request.user
            opening.save()
            form.save_m2m()
            messages.success(request, f"Opening '{opening}' added ({opening.vacancies} vacanc{'y' if opening.vacancies == 1 else 'ies'}).")
            return redirect("app:opening_detail", pk=opening.pk)
    else:
        form = JobOpeningForm(initial={"opened_on": timezone.localdate(), "vacancies": 1})
    return _form_page(request, form)


@permission_required("app.change_jobopening")
def opening_edit(request, pk):
    opening = get_object_or_404(JobOpening, pk=pk)
    if request.method == "POST":
        form = JobOpeningForm(request.POST, instance=opening)
        if form.is_valid():
            opening = form.save()
            if opening.sync_with_hires() == "closed":
                messages.info(request, "All vacancies are already filled, so the opening was closed.")
            messages.success(request, f"Opening '{opening}' updated.")
            return redirect(_safe_back(request) if request.POST.get("back") else reverse("app:opening_detail", args=[opening.pk]))
    else:
        form = JobOpeningForm(instance=opening)
    return _form_page(request, form, opening)


# ---------------------------------------------------------------------
# Close / re-open / delete
# ---------------------------------------------------------------------

@permission_required("app.change_jobopening")
def opening_close(request, pk):
    opening = get_object_or_404(_annotated(JobOpening.objects.all()), pk=pk)
    if not opening.is_active:
        messages.info(request, "This opening is already closed.")
        return redirect("app:opening_detail", pk=pk)

    hires = list(opening.joined_candidates().select_related("agency").order_by("-date_of_joining", "-id"))
    if request.method == "POST":
        form = CloseOpeningForm(request.POST, opening=opening)
        if form.is_valid():
            d = form.cleaned_data
            opening.status = d["outcome"]
            opening.closed_on = d["closed_on"]
            opening.close_remarks = d["close_remarks"]
            opening.auto_closed = False
            if d["outcome"] == ST.CLOSED:
                opening.closed_by_agency = d["closed_by_agency"]
                opening.closed_by_candidate = d["closed_by_candidate"]
            opening.save()
            if opening.status == ST.CLOSED:
                messages.success(request, f"'{opening}' closed on {opening.closed_on:%d %b %Y} by {opening.closed_by_name}.")
            else:
                messages.success(request, f"'{opening}' cancelled on {opening.closed_on:%d %b %Y}.")
            return redirect("app:opening_detail", pk=pk)
    else:
        last = hires[0] if hires else None
        form = CloseOpeningForm(opening=opening, initial={
            "outcome": ST.CLOSED,
            "closed_on": (last.date_of_joining if last and last.date_of_joining else timezone.localdate()),
            "closed_by_agency": last.agency_id if last else None,
            "closed_by_candidate": last.pk if last else None,
        })
    return render(request, "app/opening_close.html", {"o": opening, "form": form, "hires": hires})


@require_POST
@permission_required("app.change_jobopening")
def opening_reopen(request, pk):
    opening = get_object_or_404(JobOpening, pk=pk)
    opening.status = ST.OPEN
    opening.close_remarks = ""
    opening.save()
    messages.success(request, f"'{opening}' is open again.")
    return redirect("app:opening_detail", pk=pk)


@require_POST
@permission_required("app.delete_jobopening")
def opening_delete(request, pk):
    opening = get_object_or_404(JobOpening, pk=pk)
    name = str(opening)
    linked = opening.candidates.count()
    opening.delete()
    note = f" {linked} candidate(s) stay in the tracker, unlinked." if linked else ""
    messages.success(request, f"Opening '{name}' deleted.{note}")
    return redirect("app:opening_list")
