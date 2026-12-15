"""
Recruitment tracker (HR panel).

* Candidate list   - filter / search, stage badges, agency-wise summary, Excel export
* Add / edit       - one candidate (resume -> screening -> round 1 -> round 2 -> offer -> joining)
* Agencies         - manpower agencies that send profiles
* Joined candidate - "Create employee" opens the employee form pre-filled
"""

from datetime import datetime
from io import BytesIO
from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.db.models.deletion import ProtectedError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from app.crypto import normalize_phone, phone_index
from app.forms import CandidateForm, RecruitmentAgencyForm
from app.models import AuditLog, Candidate, JobOpening, Location, RecruitmentAgency
from app.permission import permission_required

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PAGE_SIZE = 50

R = Candidate.StageResult
OFFER = Candidate.OfferStatus
FINAL = Candidate.FinalStatus


def _can(user, perm):
    return user.is_superuser or user.has_perm(f"app.{perm}")


def _parse_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date() if value else None
    except ValueError:
        return None


def _safe_back(request, default_name="app:recruitment_list"):
    back = request.POST.get("back") or request.GET.get("back") or ""
    base = reverse(default_name)
    return back if back.startswith(base) else base


# ---------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------

STAGE_FILTERS = {
    "resume": ("Resume pending", Q(resume_status=R.PENDING, final_status=FINAL.IN_PROCESS)),
    "screening": ("Screening pending", Q(resume_status=R.SELECTED, screening=R.PENDING, final_status=FINAL.IN_PROCESS)),
    "round1": ("Round 1 pending", Q(screening=R.SELECTED, round1=R.PENDING, final_status=FINAL.IN_PROCESS)),
    "round2": ("Round 2 pending", Q(round1=R.SELECTED, round2=R.PENDING, final_status=FINAL.IN_PROCESS)),
    "offer": ("Ready for offer", Q(round2=R.SELECTED, status=OFFER.NOT_OFFERED, final_status=FINAL.IN_PROCESS)),
    "offered": ("Offer made / accepted, not joined", Q(status__in=[OFFER.OFFERED, OFFER.ACCEPTED], final_status=FINAL.IN_PROCESS)),
}


def _filtered_candidates(request):
    g = request.GET
    f = {
        "q": g.get("q", "").strip(),
        "agency": g.get("agency", "").strip(),
        "position": g.get("position", "").strip(),
        "opening": g.get("opening", "").strip(),
        "location": g.get("location", "").strip(),
        "final_status": g.get("final_status", "").strip(),
        "stage": g.get("stage", "").strip(),
        "date_from": g.get("date_from", "").strip(),
        "date_to": g.get("date_to", "").strip(),
    }

    qs = Candidate.objects.select_related("agency", "location", "employee")

    if f["q"]:
        qs = qs.filter(
            Q(candidate_name__icontains=f["q"])
            | Q(position__icontains=f["q"])
            | Q(remarks__icontains=f["q"])
            # mobile numbers are encrypted: full number matched via blind index
            | (Q(mobile_hash=phone_index(f["q"])) if len(normalize_phone(f["q"])) >= 10 else Q(pk__in=[]))
        )
    if f["agency"] == "direct":
        qs = qs.filter(agency__isnull=True)
    elif f["agency"].isdigit():
        qs = qs.filter(agency_id=int(f["agency"]))
    if f["position"]:
        qs = qs.filter(position__iexact=f["position"])
    if f["opening"].isdigit():
        qs = qs.filter(opening_id=int(f["opening"]))
    if f["location"].isdigit():
        qs = qs.filter(location_id=int(f["location"]))
    if f["final_status"] in FINAL.values:
        qs = qs.filter(final_status=f["final_status"])
    if f["stage"] in STAGE_FILTERS:
        qs = qs.filter(STAGE_FILTERS[f["stage"]][1])

    date_from, date_to = _parse_date(f["date_from"]), _parse_date(f["date_to"])
    if date_from:
        qs = qs.filter(received_on__gte=date_from)
    if date_to:
        qs = qs.filter(received_on__lte=date_to)

    return qs.order_by("-received_on", "-id"), f


def _agency_summary(qs):
    """Per-agency counts for the current filter (agencies are compared on these)."""
    rows = (
        qs.order_by()
        .values("agency_id", "agency__name")
        .annotate(
            profiles=Count("id"),
            shortlisted=Count("id", filter=Q(screening=R.SELECTED)),
            final_round=Count("id", filter=Q(round2=R.SELECTED)),
            offers=Count("id", filter=Q(status__in=[OFFER.OFFERED, OFFER.ACCEPTED, OFFER.DECLINED])),
            joined=Count("id", filter=Q(final_status=FINAL.JOINED)),
        )
        .order_by("-joined", "-profiles")
    )
    summary = []
    for r in rows:
        r["name"] = r["agency__name"] or "Direct / walk-in"
        r["join_rate"] = round(r["joined"] * 100 / r["profiles"]) if r["profiles"] else 0
        summary.append(r)
    return summary


# ---------------------------------------------------------------------
# Candidate list / export
# ---------------------------------------------------------------------

@permission_required("app.view_candidate")
def recruitment_list(request):
    qs, f = _filtered_candidates(request)

    stats = qs.aggregate(
        total=Count("id"),
        in_process=Count("id", filter=Q(final_status=FINAL.IN_PROCESS)),
        offers=Count("id", filter=Q(status__in=[OFFER.OFFERED, OFFER.ACCEPTED], final_status=FINAL.IN_PROCESS)),
        joined=Count("id", filter=Q(final_status=FINAL.JOINED)),
        rejected=Count("id", filter=Q(final_status=FINAL.REJECTED)),
    )

    paginator = Paginator(qs, PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))

    params = request.GET.copy()
    params.pop("page", None)

    context = {
        "page_obj": page_obj,
        "candidates": page_obj.object_list,
        "sr_start": page_obj.start_index() - 1 if paginator.count else 0,
        "stats": stats,
        "agency_summary": _agency_summary(qs),
        "f": f,
        "agencies": RecruitmentAgency.objects.order_by("-is_active", "name"),
        "locations": Location.objects.order_by("name"),
        "positions": Candidate.objects.order_by("position").values_list("position", flat=True).distinct(),
        "final_choices": FINAL.choices,
        "stage_choices": [(k, v[0]) for k, v in STAGE_FILTERS.items()],
        "querystring": params.urlencode(),
        "filtered": any(f.values()),
        "opening_filter": JobOpening.objects.filter(pk=int(f["opening"])).first() if f["opening"].isdigit() else None,
        "active_filters": sum(1 for value in f.values() if value),
        "can_add": _can(request.user, "add_candidate"),
        "can_change": _can(request.user, "change_candidate"),
        "can_delete": _can(request.user, "delete_candidate"),
        "can_view_agencies": _can(request.user, "view_recruitmentagency"),
    }
    return render(request, "app/recruitment_list.html", context)


EXPORT_COLUMNS = [
    ("Sr. No.", 7),
    ("Candidate Name", 24),
    ("Mobile", 14),
    ("Position", 20),
    ("Hiring For", 16),
    ("By Agency", 22),
    ("Profile Received On", 14),
    ("Expected Salary", 14),
    ("Availability", 14),
    ("Notice Period (days)", 12),
    ("Resume Status", 13),
    ("Screening", 12),
    ("Round 1", 12),
    ("Round 2", 12),
    ("Status", 16),
    ("Date of Joining", 14),
    ("Offered Salary", 14),
    ("Final Status", 14),
    ("Remarks", 40),
]


def build_candidates_xlsx(candidates):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Recruitment Tracker"
    ws.append([c[0] for c in EXPORT_COLUMNS])
    for i, (_, width) in enumerate(EXPORT_COLUMNS, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="3D5A45")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[cell.column_letter].width = width
    ws.freeze_panes = "C2"

    for sr, c in enumerate(candidates, start=1):
        ws.append([
            sr,
            c.candidate_name,
            c.mobile_number,
            c.position,
            c.location.name if c.location_id else "",
            c.source_name,
            c.received_on,
            float(c.expected_salary) if c.expected_salary is not None else None,
            c.get_availability_display(),
            c.notice_period_days,
            c.get_resume_status_display(),
            c.get_screening_display(),
            c.get_round1_display(),
            c.get_round2_display(),
            c.get_status_display(),
            c.date_of_joining,
            float(c.offered_salary) if c.offered_salary is not None else None,
            c.get_final_status_display(),
            c.remarks,
        ])
    for row in ws.iter_rows(min_row=2):
        row[6].number_format = "DD-MM-YYYY"
        row[15].number_format = "DD-MM-YYYY"
        row[7].number_format = "#,##0"
        row[16].number_format = "#,##0"
    ws.auto_filter.ref = ws.dimensions

    out = BytesIO()
    wb.save(out)
    return out.getvalue()


@permission_required("app.view_candidate")
def recruitment_export(request):
    qs, _ = _filtered_candidates(request)
    response = HttpResponse(build_candidates_xlsx(qs), content_type=XLSX)
    stamp = timezone.localdate().strftime("%Y-%m-%d")
    response["Content-Disposition"] = f'attachment; filename="recruitment_tracker_{stamp}.xlsx"'
    return response


# ---------------------------------------------------------------------
# Candidate add / edit / delete
# ---------------------------------------------------------------------

STAGE_HINTS = {
    "resume_status": "CV matches the requirement",
    "screening": "HR / phone screening call",
    "round1": "First interview",
    "round2": "Final interview or trial",
}


def _candidate_form_page(request, form, candidate=None):
    return render(request, "app/candidate_form.html", {
        "form": form,
        "candidate": candidate,
        "positions": Candidate.objects.order_by("position").values_list("position", flat=True).distinct(),
        "back": _safe_back(request),
        "can_add_employee": _can(request.user, "add_employee"),
        "can_delete": candidate is not None and _can(request.user, "delete_candidate"),
        "stage_fields": [f for f, _ in Candidate.STAGES],
        "stage_rows": [
            (form[name], STAGE_HINTS[name]) for name, _ in Candidate.STAGES
        ],
        "today": timezone.localdate(),
        "opening_data": form.opening_data,
    })


def pipeline_steps(c):
    """Resume -> Screening -> Round 1 -> Round 2 -> Offer -> Joining, with a state for each step."""
    steps, blocked, current_set = [], False, False
    for field, label in Candidate.STAGES:
        value = getattr(c, field)
        if blocked:
            steps.append({"label": label, "state": "upcoming", "note": "", "icon": ""})
        elif value == R.SELECTED:
            steps.append({"label": label, "state": "done", "note": "Selected", "icon": "bi-check-lg"})
        elif value == R.REJECTED:
            steps.append({"label": label, "state": "bad", "note": "Rejected", "icon": "bi-x-lg"})
            blocked = True
        else:
            state = "upcoming" if current_set else "current"
            steps.append({"label": label, "state": state, "note": "Waiting" if state == "current" else "", "icon": ""})
            current_set = blocked = True

    offer = {
        OFFER.ACCEPTED: ("done", "Offer accepted", "bi-check-lg"),
        OFFER.OFFERED: ("warn", "Offer made - awaiting reply", "bi-envelope"),
        OFFER.DECLINED: ("bad", "Offer declined", "bi-x-lg"),
        OFFER.ON_HOLD: ("warn", "On hold", "bi-pause"),
    }.get(c.status)
    if offer:
        state, note, icon = offer
    elif blocked:
        state, note, icon = "upcoming", "", ""
    else:
        state, note, icon = "current", "Ready to make an offer", ""
    steps.append({"label": "Offer", "state": state, "note": note, "icon": icon})

    doj = f"{c.date_of_joining:%d %b %Y}" if c.date_of_joining else ""
    if c.final_status == FINAL.JOINED:
        state, note, icon = "done", f"Joined on {doj}" if doj else "Joined", "bi-person-check"
    elif c.final_status == FINAL.NOT_JOINED:
        state, note, icon = "bad", "Did not join", "bi-x-lg"
    elif c.final_status == FINAL.REJECTED:
        state, note, icon = "bad", "Rejected", "bi-x-lg"
    elif c.final_status == FINAL.ON_HOLD:
        state, note, icon = "warn", "On hold", "bi-pause"
    elif c.status == OFFER.ACCEPTED:
        state, note, icon = "current", f"Expected {doj}" if doj else "Joining date not set", ""
    else:
        state, note, icon = "upcoming", "", ""
    steps.append({"label": "Joining", "state": state, "note": note, "icon": icon})
    return steps


def _activity(candidate, limit=25):
    """This candidate's change history (newest first) in plain words."""
    rows = []
    logs = AuditLog.objects.filter(
        model_label="app.candidate", object_id=str(candidate.pk)
    ).order_by("-created_at", "-id")[:limit]
    for log in logs:
        changes = []
        if log.action == AuditLog.Action.UPDATE:
            for field, pair in (log.changes or {}).items():
                old, new = (list(pair) + ["", ""])[:2] if isinstance(pair, (list, tuple)) else ("", pair)
                changes.append({"field": field, "old": old or "-", "new": new or "-"})
        rows.append({
            "when": log.created_at,
            "who": log.username or "system",
            "action": log.action,
            "title": "Profile added" if log.action == AuditLog.Action.CREATE else "Updated",
            "changes": changes,
        })
    return rows


@permission_required("app.view_candidate")
def candidate_detail(request, pk):
    candidate = get_object_or_404(
        Candidate.objects.select_related("agency", "location", "employee", "created_by", "opening"), pk=pk
    )
    today = timezone.localdate()
    mobile = "".join(ch for ch in candidate.mobile_number if ch.isdigit())
    if len(mobile) == 10:
        mobile = "91" + mobile  # India country code for WhatsApp links
    salary_gap = None
    if candidate.expected_salary and candidate.offered_salary is not None:
        diff = candidate.offered_salary - candidate.expected_salary
        salary_gap = {
            "amount": abs(diff),
            "pct": round(abs(diff) * 100 / candidate.expected_salary),
            "direction": "above" if diff > 0 else "below" if diff < 0 else "equal",
        }
    return render(request, "app/candidate_profile.html", {
        "c": candidate,
        "steps": pipeline_steps(candidate),
        "stages": [(label, getattr(candidate, f), getattr(candidate, f"get_{f}_display")()) for f, label in Candidate.STAGES],
        "activity": _activity(candidate),
        "whatsapp": mobile if len(mobile) >= 11 else "",
        "salary_gap": salary_gap,
        "today": today,
        "days_in_pipeline": (today - candidate.received_on).days if candidate.received_on else None,
        "back": _safe_back(request),
        "can_change": _can(request.user, "change_candidate"),
        "can_delete": _can(request.user, "delete_candidate"),
        "can_add_employee": _can(request.user, "add_employee"),
    })


@permission_required("app.add_candidate")
def candidate_add(request):
    if request.method == "POST":
        form = CandidateForm(request.POST)
        if form.is_valid():
            candidate = form.save(commit=False)
            candidate.created_by = request.user
            candidate.save()
            messages.success(request, f"Candidate '{candidate.candidate_name}' added ({candidate.position}).")
            if request.POST.get("save_and_add"):
                query = urlencode({"agency": candidate.agency_id or "", "position": candidate.position,
                                   "opening": candidate.opening_id or ""})
                return redirect(f"{reverse('app:candidate_add')}?{query}")
            return redirect(_safe_back(request))
    else:
        initial = {"received_on": timezone.localdate()}
        if request.GET.get("agency", "").isdigit():
            initial["agency"] = int(request.GET["agency"])
        if request.GET.get("position"):
            initial["position"] = request.GET["position"][:120]
        if request.GET.get("opening", "").isdigit():
            opening = JobOpening.objects.filter(pk=int(request.GET["opening"])).first()
            if opening:
                initial.update({"opening": opening.pk, "position": opening.title, "location": opening.location_id})
        form = CandidateForm(initial=initial)
    return _candidate_form_page(request, form)


@permission_required("app.change_candidate")
def candidate_edit(request, pk):
    candidate = get_object_or_404(Candidate.objects.select_related("agency", "employee"), pk=pk)
    if request.method == "POST":
        form = CandidateForm(request.POST, instance=candidate)
        if form.is_valid():
            candidate = form.save()
            messages.success(request, f"Candidate '{candidate.candidate_name}' updated - {candidate.current_stage}.")
            return redirect(_safe_back(request))
    else:
        form = CandidateForm(instance=candidate)
    return _candidate_form_page(request, form, candidate)


@require_POST
@permission_required("app.delete_candidate")
def candidate_delete(request, pk):
    candidate = get_object_or_404(Candidate, pk=pk)
    name = candidate.candidate_name
    candidate.delete()
    messages.success(request, f"Candidate '{name}' deleted.")
    back = _safe_back(request)
    if back.startswith(reverse("app:candidate_detail", args=[pk])):
        back = reverse("app:recruitment_list")  # the profile no longer exists
    return redirect(back)


# ---------------------------------------------------------------------
# Agencies
# ---------------------------------------------------------------------

@permission_required("app.view_recruitmentagency")
def agency_list(request, form=None):
    agencies = RecruitmentAgency.objects.annotate(
        profiles=Count("candidates", distinct=True),
        in_process=Count("candidates", filter=Q(candidates__final_status=FINAL.IN_PROCESS), distinct=True),
        joined=Count("candidates", filter=Q(candidates__final_status=FINAL.JOINED), distinct=True),
        positions_closed=Count("closed_openings", filter=Q(closed_openings__status=JobOpening.Status.CLOSED), distinct=True),
    ).order_by("-is_active", "name")
    can_add = _can(request.user, "add_recruitmentagency")
    return render(request, "app/recruitment_agencies.html", {
        "agencies": agencies,
        "form": form or (RecruitmentAgencyForm(initial={"is_active": True}) if can_add else None),
        "can_add": can_add,
        "can_change": _can(request.user, "change_recruitmentagency"),
        "can_delete": _can(request.user, "delete_recruitmentagency"),
    })


@require_POST
@permission_required("app.add_recruitmentagency")
def agency_add(request):
    form = RecruitmentAgencyForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Agency not saved - please check the form.")
        return agency_list(request, form=form)
    agency = form.save()
    messages.success(request, f"Agency '{agency.name}' added.")
    return redirect("app:agency_list")


@permission_required("app.change_recruitmentagency")
def agency_edit(request, pk):
    agency = get_object_or_404(RecruitmentAgency, pk=pk)
    if request.method == "POST":
        form = RecruitmentAgencyForm(request.POST, instance=agency)
        if form.is_valid():
            agency = form.save()
            messages.success(request, f"Agency '{agency.name}' updated.")
            return redirect("app:agency_list")
    else:
        form = RecruitmentAgencyForm(instance=agency)
    return render(request, "app/agency_form.html", {"form": form, "agency": agency})


@require_POST
@permission_required("app.delete_recruitmentagency")
def agency_delete(request, pk):
    agency = get_object_or_404(RecruitmentAgency, pk=pk)
    try:
        agency.delete()
    except ProtectedError:
        messages.error(
            request,
            f"'{agency.name}' has candidates linked to it, so it can't be deleted. "
            "Edit it and untick Active instead.",
        )
    else:
        messages.success(request, f"Agency '{agency.name}' deleted.")
    return redirect("app:agency_list")
