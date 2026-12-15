"""
Biometric integration views.

HR pages   : /biometric/            settings, devices, punches, sync history
Device push: /iclock/cdata, /iclock/getrequest, /iclock/devicecmd   (ADMS)
REST API   : /api/v1/punches/       POST punches   (X-API-Key header)
             /api/v1/attendance/    GET attendance (X-API-Key header)
"""

import hmac
import json
from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from app.forms_biometric import BiometricDeviceForm, BiometricSettingsForm
from app.models import (
    Attendance,
    BiometricDevice,
    BiometricSettings,
    PunchLog,
    PunchSyncRun,
)
from app.permission import permission_required
from app.services.biometric.adms import handshake_response, parse_attlog
from app.services.biometric.providers import ProviderError, get_provider, run_sync
from app.services.biometric.punches import (
    build_attendance,
    get_or_register_device,
    link_unmatched_punches,
    rebuild_for_affected,
    store_punches,
)

# ---------------------------------------------------------------------
# HR PAGES
# ---------------------------------------------------------------------


@permission_required("app.view_punchlog")
def biometric_home(request):
    settings = BiometricSettings.get_solo()
    can_manage = request.user.is_superuser or request.user.has_perm("app.manage_biometric")

    if request.method == "POST":
        if not can_manage:
            messages.error(request, "You cannot change biometric settings.")
            return redirect("app:biometric")
        form = BiometricSettingsForm(request.POST, instance=settings)
        if form.is_valid():
            form.save()
            messages.success(request, "Biometric settings saved.")
            return redirect("app:biometric")
    else:
        form = BiometricSettingsForm(instance=settings)

    if not can_manage:
        for field in form.fields.values():
            field.disabled = True

    punches = PunchLog.objects.select_related("employee", "device")
    q = request.GET.get("q", "").strip()
    if q:
        punches = punches.filter(employee_code__icontains=q) | punches.filter(employee__name__icontains=q)
    if request.GET.get("unmatched"):
        punches = punches.filter(employee__isnull=True)
    page = Paginator(punches.order_by("-punch_time"), 25).get_page(request.GET.get("page"))

    base_url = request.build_absolute_uri("/").rstrip("/")

    return render(request, "app/biometric.html", {
        "settings": settings,
        "form": form,
        "can_manage": can_manage,
        "devices": BiometricDevice.objects.select_related("location"),
        "device_form": BiometricDeviceForm(),
        "punches": page,
        "page_obj": page,
        "runs": PunchSyncRun.objects.all()[:10],
        "unmatched_count": PunchLog.objects.filter(employee__isnull=True).count(),
        "unmatched_codes": list(
            PunchLog.objects.filter(employee__isnull=True)
            .values_list("employee_code", flat=True).distinct()[:30]
        ),
        "punch_total": PunchLog.objects.count(),
        "adms_url": base_url,
        "api_base": base_url + "/api/v1/",
        "q": q,
        "today": timezone.localdate(),
    })


@require_POST
@permission_required("app.manage_biometric")
def biometric_test(request):
    settings = BiometricSettings.get_solo()
    today = timezone.localdate()
    provider = None
    try:
        provider = get_provider(settings)
        records = provider.fetch(today - timedelta(days=1), today)
        sample = ", ".join(f"{r['code']} @ {r['time']}" for r in records[:5])
        messages.success(
            request,
            f"Connected to {provider.name}. {len(records)} punch(es) for yesterday+today."
            + (f" Sample: {sample}" if sample else "")
            + " (Nothing was saved - use Sync now.)",
        )
    except ProviderError as exc:
        messages.error(request, f"Connection failed: {exc}")
        raw = getattr(provider, "last_raw_response", "")
        if raw:
            messages.info(request, f"Server said: {raw[:500]}")
    return redirect("app:biometric")


@require_POST
@permission_required("app.manage_biometric")
def biometric_sync(request):
    date_from = parse_date(request.POST.get("from_date", "") or "")
    date_to = parse_date(request.POST.get("to_date", "") or "")
    run = run_sync(date_from, date_to, triggered_by=request.user.get_username())
    (messages.success if run.ok else messages.error)(request, f"Sync: {run.message}")
    return redirect("app:biometric")


@require_POST
@permission_required("app.manage_biometric")
def biometric_rebuild(request):
    date_from = parse_date(request.POST.get("from_date", "") or "")
    date_to = parse_date(request.POST.get("to_date", "") or "")
    today = timezone.localdate()
    date_to = min(date_to or today, today)
    date_from = date_from or (date_to - timedelta(days=6))
    if date_from > date_to:
        messages.error(request, "From date must be before To date.")
        return redirect("app:biometric")

    with transaction.atomic():
        linked = link_unmatched_punches()
        changed = build_attendance(date_from, date_to)
    messages.success(
        request,
        f"Attendance rebuilt from punches for {date_from:%d-%m-%Y} to {date_to:%d-%m-%Y}: "
        f"{changed} day(s) updated, {linked} previously unmatched punch(es) linked. "
        "Manually corrected days and Excel-imported days without punches were kept.",
    )
    return redirect("app:biometric")


@require_POST
@permission_required("app.manage_biometric")
def biometric_device_save(request, pk=None):
    device = get_object_or_404(BiometricDevice, pk=pk) if pk else None
    form = BiometricDeviceForm(request.POST, instance=device)
    if form.is_valid():
        form.save()
        messages.success(request, "Device saved.")
    else:
        messages.error(request, "Device not saved: " + "; ".join(
            f"{k}: {', '.join(v)}" for k, v in form.errors.items()
        ))
    return redirect("app:biometric")


@require_POST
@permission_required("app.manage_biometric")
def biometric_device_toggle(request, pk):
    device = get_object_or_404(BiometricDevice, pk=pk)
    device.is_approved = not device.is_approved
    fields = ["is_approved"]
    if device.is_approved:
        # Re-learn the device IP on its next push (use this if the IP changed).
        device.ip_address = None
        fields.append("ip_address")
    device.save(update_fields=fields)
    messages.success(
        request,
        f"{device} {'approved - its punches are now used. Its IP address is locked on the next push' if device.is_approved else 'blocked'}."
        " Use 'Rebuild attendance' to apply to past days.",
    )
    return redirect("app:biometric")


# ---------------------------------------------------------------------
# DEVICE PUSH (ADMS)
# ---------------------------------------------------------------------

def _text(body, status=200):
    return HttpResponse(body, content_type="text/plain", status=status)


def _client_ip(request):
    from app.security import client_ip

    return client_ip(request) or None


def _is_spoofed_device(serial, request):
    """
    True when `serial` belongs to an APPROVED device that is locked to a
    different IP address - i.e. someone else is pretending to be it.
    """
    known = (
        BiometricDevice.objects
        .filter(serial_number=serial, is_approved=True)
        .exclude(ip_address__isnull=True)
        .first()
    )
    return known is not None and known.ip_address != _client_ip(request)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def adms_cdata(request):
    settings = BiometricSettings.get_solo()
    serial = request.GET.get("SN", "").strip()
    if not settings.adms_enabled or not serial:
        return _text("ERROR: push disabled", status=403)
    if _is_spoofed_device(serial, request):
        return _text("ERROR: unknown source", status=403)

    # New devices are registered as "not approved" until HR approves them.
    device = get_or_register_device(serial, ip=_client_ip(request), auto_approve=False)

    if request.method == "GET":
        if request.GET.get("pushver") or request.GET.get("options"):
            info = request.GET.get("pushver", "")
            if info and device.firmware_info != info:
                device.firmware_info = info[:255]
                device.save(update_fields=["firmware_info"])
        return _text(handshake_response(serial))

    table = request.GET.get("table", "").upper()
    body = request.body.decode("utf-8", errors="replace")

    if table == "ATTLOG":
        records = parse_attlog(body, serial)
        result = store_punches(records, source="ADMS", device=device)
        if device.is_approved:
            rebuild_for_affected(result["affected"], settings=settings)
        return _text(f"OK: {result['received']}")

    # OPERLOG, USERINFO, ATTPHOTO, etc. are acknowledged but not stored.
    return _text("OK")


@csrf_exempt
def adms_getrequest(request):
    serial = request.GET.get("SN", "").strip()
    settings = BiometricSettings.get_solo()
    if settings.adms_enabled and serial and not _is_spoofed_device(serial, request):
        get_or_register_device(serial, ip=_client_ip(request), auto_approve=False)
    return _text("OK")


@csrf_exempt
def adms_devicecmd(request):
    return _text("OK")


# ---------------------------------------------------------------------
# BeeProton PeopleDesk REST API
# ---------------------------------------------------------------------

def _api_auth(request):
    settings = BiometricSettings.get_solo()
    if not settings.inbound_api_enabled:
        return None, JsonResponse({"error": "API is disabled in BeeProton PeopleDesk Biometric settings."}, status=403)

    key = request.headers.get("X-API-Key", "")
    auth = request.headers.get("Authorization", "")
    if not key and auth.lower().startswith(("token ", "bearer ")):
        key = auth.split(" ", 1)[1].strip()

    expected = settings.inbound_api_key
    if not expected:
        return None, JsonResponse({"error": "API key is not configured on the server."}, status=503)
    if not key or not hmac.compare_digest(key.encode(), expected.encode()):
        return None, JsonResponse({"error": "Invalid or missing API key."}, status=401)
    return settings, None


@csrf_exempt
@require_http_methods(["POST"])
def api_punches(request):
    """
    POST /api/v1/punches/
    Header: X-API-Key: <key>
    Body: {"punches": [{"employee_code": "100", "punch_time": "2026-10-13 09:01:00",
                         "direction": "IN", "device_serial": "ABC123"}]}
    (a bare JSON list is also accepted)
    """
    settings, error = _api_auth(request)
    if error:
        return error

    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"error": "Body must be JSON."}, status=400)

    items = payload.get("punches") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return JsonResponse({"error": "Expected a list under 'punches'."}, status=400)
    if len(items) > 5000:
        return JsonResponse({"error": "Send at most 5000 punches per request."}, status=400)

    records = [
        {
            "code": item.get("employee_code") or item.get("code") or item.get("EmployeeCode"),
            "time": item.get("punch_time") or item.get("time") or item.get("LogDate"),
            "direction": item.get("direction") or item.get("Direction") or "",
            "serial": item.get("device_serial") or item.get("serial") or item.get("SerialNumber") or "",
            "raw": json.dumps(item)[:500],
        }
        for item in items if isinstance(item, dict)
    ]
    result = store_punches(records, source="REST")
    updated = rebuild_for_affected(result["affected"], settings=settings)

    return JsonResponse({
        "received": result["received"],
        "new": result["new"],
        "duplicates": result["duplicates"],
        "invalid": result["invalid"],
        "attendance_updated": updated,
    })


@csrf_exempt
@require_http_methods(["GET"])
def api_attendance(request):
    """
    GET /api/v1/attendance/?from=2026-10-01&to=2026-10-13&employee=100
    Header: X-API-Key: <key>
    """
    _, error = _api_auth(request)
    if error:
        return error

    today = timezone.localdate()
    date_to = parse_date(request.GET.get("to", "") or "") or today
    date_from = parse_date(request.GET.get("from", "") or "") or (date_to - timedelta(days=6))
    if (date_to - date_from).days > 62:
        return JsonResponse({"error": "Maximum range is 62 days."}, status=400)

    rows = Attendance.objects.select_related("employee").filter(
        attendance_date__range=[date_from, date_to],
    ).order_by("attendance_date", "employee__emp_id")
    if request.GET.get("employee"):
        rows = rows.filter(employee__emp_id=request.GET["employee"])

    return JsonResponse({
        "from": str(date_from),
        "to": str(date_to),
        "count": rows.count(),
        "attendance": [
            {
                "employee_code": r.employee.emp_id,
                "employee_name": r.employee.name,
                "date": str(r.attendance_date),
                "status": r.status,
                "status_label": r.get_status_display(),
                "in_time": r.in_time.strftime("%H:%M") if r.in_time else None,
                "out_time": r.out_time.strftime("%H:%M") if r.out_time else None,
                "worked_hours": r.duration_hours,
                "late_minutes": r.late_minutes,
                "is_late_mark": r.is_late_mark,
                "missing_punch": r.missing_punch,
                "overtime_hours": r.overtime_hours,
                "source": r.source,
            }
            for r in rows[:20000]
        ],
    })
