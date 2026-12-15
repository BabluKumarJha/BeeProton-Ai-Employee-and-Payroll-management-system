"""
Holiday calendar pages (HR panel).

* Holiday list  - view / filter / export the calendar, edit or delete entries
* Add holiday   - one holiday (all locations or chosen outlets)
* Import        - bulk CSV / Excel upload, with downloadable template
"""

import logging

from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from app.forms import HolidayAddForm, HolidayForm, HolidayImportForm
from app.models import Holiday, Location
from app.permission import permission_required
from app.services.holiday_importer import (
    HolidayImportError,
    build_export_xlsx,
    build_template_xlsx,
    parse_holiday_file,
    recalculate_for_dates,
    save_holiday_rows,
)

logger = logging.getLogger(__name__)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
REPORT_KEY = "holiday_import_report"


def _can(user, perm):
    return user.is_superuser or user.has_perm(f"app.{perm}")


def _list_url(year=None, tab=None):
    url = reverse("app:holiday_list")
    params = []
    if year:
        params.append(f"year={year}")
    if tab:
        params.append(f"tab={tab}")
    return url + ("?" + "&".join(params) if params else "")


def _recalc_message(request, dates):
    checked, changed = recalculate_for_dates(dates)
    if checked:
        messages.info(
            request,
            f"Attendance re-checked for {checked} record(s); {changed} changed. "
            "Hand-corrected days were not touched. Re-generate payroll for "
            "affected months.",
        )


def _filtered_holidays(request):
    today = timezone.localdate()
    year_param = request.GET.get("year", "").strip()
    if year_param == "all":
        year = "all"
    else:
        try:
            year = int(year_param) if year_param else today.year
        except ValueError:
            year = today.year

    location_param = request.GET.get("location", "").strip()
    q = request.GET.get("q", "").strip()

    holidays = Holiday.objects.select_related("location")
    if year != "all":
        holidays = holidays.filter(holiday_date__year=year)
    if location_param == "common":
        holidays = holidays.filter(location__isnull=True)
    elif location_param.isdigit():
        # Holidays that apply at this outlet = its own + company-wide ones.
        holidays = holidays.filter(
            Q(location_id=int(location_param)) | Q(location__isnull=True)
        )
    if q:
        holidays = holidays.filter(name__icontains=q)

    return holidays.order_by("holiday_date", "location__name"), year, location_param, q


@permission_required("app.view_holiday")
def holiday_list(request, add_form=None, import_form=None, active_tab=None):
    holidays, year, location_param, q = _filtered_holidays(request)
    today = timezone.localdate()

    holiday_list_ = list(holidays)
    months = []
    for h in holiday_list_:
        key = h.holiday_date.strftime("%B %Y")
        if not months or months[-1]["label"] != key:
            months.append({"label": key, "items": []})
        months[-1]["items"].append(h)

    years = sorted(
        {d.year for d in Holiday.objects.dates("holiday_date", "year")}
        | {today.year, today.year + 1},
        reverse=True,
    )

    can_add = _can(request.user, "add_holiday")
    tab = active_tab or request.GET.get("tab") or "list"
    if tab not in {"list", "add", "import"} or (tab != "list" and not can_add):
        tab = "list"

    context = {
        "months": months,
        "total": len(holiday_list_),
        "paid_total": sum(1 for h in holiday_list_ if h.is_paid),
        "common_total": sum(1 for h in holiday_list_ if not h.location_id),
        "next_holiday": Holiday.objects.filter(holiday_date__gte=today)
        .select_related("location").order_by("holiday_date").first(),
        "today": today,
        "years": years,
        "year": year,
        "location_param": location_param,
        "q": q,
        "locations": Location.objects.all(),
        "can_add": can_add,
        "can_change": _can(request.user, "change_holiday"),
        "can_delete": _can(request.user, "delete_holiday"),
        "add_form": add_form or HolidayAddForm(initial={"is_paid": True, "recalculate": True}),
        "import_form": import_form or HolidayImportForm(
            initial={"update_existing": True, "recalculate": True, "default_year": today.year}
        ),
        "tab": tab,
        "import_report": request.session.pop(REPORT_KEY, None),
        "query_string": request.GET.urlencode(),
    }
    return render(request, "app/holidays.html", context)


@require_POST
@permission_required("app.add_holiday")
def holiday_add(request):
    form = HolidayAddForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Holiday not saved - please check the form.")
        return holiday_list(request, add_form=form, active_tab="add")

    data = form.cleaned_data
    with transaction.atomic():
        for loc in data["targets"]:
            Holiday.objects.create(
                holiday_date=data["holiday_date"],
                name=data["name"].strip(),
                location=loc,
                is_paid=data["is_paid"],
            )

    where = ", ".join(l.name for l in data["targets"] if l) or "all locations"
    messages.success(
        request,
        f"Holiday '{data['name']}' added on {data['holiday_date']:%d %b %Y} for {where}.",
    )
    if data.get("recalculate"):
        _recalc_message(request, {data["holiday_date"]})
    return redirect(_list_url(data["holiday_date"].year))


@permission_required("app.change_holiday")
def holiday_edit(request, pk):
    holiday = get_object_or_404(Holiday, pk=pk)
    old_date = holiday.holiday_date

    if request.method == "POST":
        form = HolidayForm(request.POST, instance=holiday)
        if form.is_valid():
            holiday = form.save()
            messages.success(request, f"Holiday '{holiday.name}' updated.")
            if form.cleaned_data.get("recalculate"):
                _recalc_message(request, {old_date, holiday.holiday_date})
            return redirect(_list_url(holiday.holiday_date.year))
    else:
        form = HolidayForm(instance=holiday, initial={"recalculate": True})

    return render(request, "app/holiday_form.html", {"form": form, "holiday": holiday})


@require_POST
@permission_required("app.delete_holiday")
def holiday_delete(request, pk):
    holiday = get_object_or_404(Holiday, pk=pk)
    name, day = holiday.name, holiday.holiday_date
    holiday.delete()
    messages.success(request, f"Holiday '{name}' ({day:%d %b %Y}) deleted.")
    if request.POST.get("recalculate", "1") == "1":
        _recalc_message(request, {day})
    return redirect(_list_url(day.year))


@require_POST
@permission_required("app.delete_holiday")
def holiday_bulk_delete(request):
    ids = [int(i) for i in request.POST.getlist("ids") if str(i).isdigit()]
    holidays = Holiday.objects.filter(pk__in=ids)
    dates = set(holidays.values_list("holiday_date", flat=True))
    count = holidays.count()
    if not count:
        messages.warning(request, "Select at least one holiday to delete.")
    else:
        holidays.delete()
        messages.success(request, f"{count} holiday(s) deleted.")
        if request.POST.get("recalculate") == "1":
            _recalc_message(request, dates)
    back = request.POST.get("back") or ""
    if not back.startswith(reverse("app:holiday_list")):
        back = _list_url()
    return redirect(back)


@require_POST
@permission_required("app.add_holiday")
def holiday_import(request):
    form = HolidayImportForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, "Import failed - please check the form.")
        return holiday_list(request, import_form=form, active_tab="import")

    upload = form.cleaned_data["file"]
    try:
        rows, errors = parse_holiday_file(upload, form.cleaned_data.get("default_year"))
    except HolidayImportError as exc:
        messages.error(request, f"Import failed: {exc}")
        return holiday_list(request, import_form=form, active_tab="import")
    except Exception as exc:  # noqa: BLE001
        logger.exception("Holiday import failed")
        messages.error(request, f"Import failed: {exc}")
        return holiday_list(request, import_form=form, active_tab="import")

    if not rows:
        request.session[REPORT_KEY] = {
            "file": upload.name, "created": 0, "updated": 0, "unchanged": 0,
            "errors": errors or ["No holiday rows found in the file."],
            "notes": [],
        }
        messages.error(request, "No holidays were imported.")
        return redirect(_list_url(tab="import"))

    result = save_holiday_rows(rows, update_existing=form.cleaned_data["update_existing"])

    request.session[REPORT_KEY] = {
        "file": upload.name,
        "created": result["created"],
        "updated": result["updated"],
        "unchanged": result["unchanged"],
        "errors": errors,
        "notes": result["details"],
    }

    summary = (
        f"Holiday import finished: {result['created']} added, "
        f"{result['updated']} updated, {result['unchanged']} already up to date"
    )
    if errors:
        summary += f", {len(errors)} row(s) skipped (see report)"
    messages.success(request, summary + ".")

    if form.cleaned_data.get("recalculate"):
        _recalc_message(request, result["dates"])

    years = sorted({r["date"].year for r in rows})
    return redirect(_list_url(years[0] if len(years) == 1 else "all"))


@permission_required("app.view_holiday")
def holiday_template(request):
    response = HttpResponse(build_template_xlsx(), content_type=XLSX)
    response["Content-Disposition"] = 'attachment; filename="holiday_list_template.xlsx"'
    return response


@permission_required("app.view_holiday")
def holiday_export(request):
    holidays, year, _, _ = _filtered_holidays(request)
    response = HttpResponse(build_export_xlsx(holidays), content_type=XLSX)
    suffix = "all" if year == "all" else year
    response["Content-Disposition"] = f'attachment; filename="holiday_list_{suffix}.xlsx"'
    return response
