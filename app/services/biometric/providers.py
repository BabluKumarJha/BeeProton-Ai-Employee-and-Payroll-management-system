"""
Vendor API clients that PULL punches into BeeProton PeopleDesk.

Add a new vendor by writing a class with `fetch(date_from, date_to)`
returning a list of {"code", "time", "direction", "serial", "raw"} dicts
and registering it in PROVIDERS.
"""

import xml.etree.ElementTree as ET
from datetime import datetime, time, timedelta
from xml.sax.saxutils import escape

import requests


class ProviderError(Exception):
    pass


class BaseProvider:
    name = "base"

    def __init__(self, settings):
        self.settings = settings
        self.last_raw_response = ""

    def serials(self):
        from app.models import BiometricDevice

        serials = list(
            BiometricDevice.objects.filter(pull_via_api=True, is_approved=True)
            .values_list("serial_number", flat=True)
        )
        # No device registered yet -> one call with empty serial
        # (many servers then return logs for all devices).
        return serials or [""]

    def fetch(self, date_from, date_to):
        raise NotImplementedError

    def _range(self, date_from, date_to):
        fmt = self.settings.api_date_format or "%Y-%m-%d %H:%M:%S"
        start = datetime.combine(date_from, time.min)
        end = datetime.combine(date_to, time(23, 59, 59))
        return start.strftime(fmt), end.strftime(fmt)


class EsslSoapProvider(BaseProvider):
    """
    eSSL eBioserver / eTimeTrackLite Web - WebAPIService.asmx
    Method: GetTransactionsLog(FromDate, ToDate, SerialNumber, UserName,
                               UserPassword, strDataList)
    strDataList comes back as lines "EmployeeCode<TAB>yyyy-MM-dd HH:mm:ss<TAB>Direction..."
    """

    name = "eSSL SOAP"
    SOAP_ACTION = "http://tempuri.org/GetTransactionsLog"

    def _envelope(self, from_s, to_s, serial):
        s = self.settings
        return (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
            'xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
            "<soap:Body>"
            '<GetTransactionsLog xmlns="http://tempuri.org/">'
            f"<FromDate>{escape(from_s)}</FromDate>"
            f"<ToDate>{escape(to_s)}</ToDate>"
            f"<SerialNumber>{escape(serial)}</SerialNumber>"
            f"<UserName>{escape(s.api_username)}</UserName>"
            f"<UserPassword>{escape(s.api_password)}</UserPassword>"
            "<strDataList></strDataList>"
            "</GetTransactionsLog>"
            "</soap:Body>"
            "</soap:Envelope>"
        )

    @staticmethod
    def _find_text(root, tag):
        for el in root.iter():
            if el.tag.split("}")[-1] == tag:
                return el.text or ""
        return None

    @staticmethod
    def parse_data_list(text, serial=""):
        records = []
        for line in (text or "").replace(";", "\n").splitlines():
            line = line.strip()
            if not line:
                continue
            parts = [p.strip() for p in (line.split("\t") if "\t" in line else line.split(","))]
            if len(parts) < 2:
                continue
            records.append({
                "code": parts[0],
                "time": parts[1],
                "direction": parts[2] if len(parts) > 2 else "",
                "serial": serial,
                "raw": line,
            })
        return records

    def fetch(self, date_from, date_to):
        s = self.settings
        if not s.api_url:
            raise ProviderError("API URL is not set.")
        from_s, to_s = self._range(date_from, date_to)
        records = []
        for serial in self.serials():
            try:
                response = requests.post(
                    s.api_url,
                    data=self._envelope(from_s, to_s, serial).encode("utf-8"),
                    headers={
                        "Content-Type": "text/xml; charset=utf-8",
                        "SOAPAction": self.SOAP_ACTION,
                    },
                    timeout=s.api_timeout_seconds,
                )
            except requests.RequestException as exc:
                raise ProviderError(f"Cannot reach eSSL server: {exc}") from exc

            self.last_raw_response = response.text[:3000]
            if response.status_code != 200:
                raise ProviderError(
                    f"eSSL server returned HTTP {response.status_code} for serial "
                    f"'{serial}': {response.text[:300]}"
                )
            head = response.content.lower()
            if b"<!doctype" in head or b"<!entity" in head:
                raise ProviderError("eSSL response refused: XML DOCTYPE/ENTITY is not allowed.")
            try:
                root = ET.fromstring(response.content)  # nosec B314 - DOCTYPE/ENTITY rejected above
            except ET.ParseError as exc:
                raise ProviderError(f"eSSL response is not valid XML: {exc}") from exc

            result = (self._find_text(root, "GetTransactionsLogResult") or "").strip()
            data = self._find_text(root, "strDataList")
            if data is None:
                raise ProviderError(f"Unexpected eSSL response (no strDataList). Result: {result}")
            if result and result.lower() not in {"true", "success", "1", "ok"} and not data.strip():
                # eSSL puts error text such as "Invalid user" in the result
                if any(w in result.lower() for w in ("invalid", "error", "fail", "denied")):
                    raise ProviderError(f"eSSL API error for serial '{serial}': {result}")

            records.extend(self.parse_data_list(data, serial=serial))
        return records


class JsonRestProvider(BaseProvider):
    """
    Any JSON API returning a list of punches. URL placeholders:
    {from} {to} {serial} {api_key}. Field names are configured in settings.
    """

    name = "JSON REST"

    @staticmethod
    def _find_list(payload):
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            for value in payload.values():
                found = JsonRestProvider._find_list(value)
                if found:
                    return found
        return []

    def fetch(self, date_from, date_to):
        s = self.settings
        if not s.api_url:
            raise ProviderError("API URL is not set.")
        from_s, to_s = self._range(date_from, date_to)

        headers = {"Accept": "application/json"}
        if s.api_key:
            headers["X-API-Key"] = s.api_key
        auth = (s.api_username, s.api_password) if s.api_username else None

        serials = self.serials() if "{serial}" in s.api_url else [""]
        records = []
        for serial in serials:
            url = (
                s.api_url.replace("{from}", requests.utils.quote(from_s))
                .replace("{to}", requests.utils.quote(to_s))
                .replace("{serial}", requests.utils.quote(serial))
                .replace("{api_key}", requests.utils.quote(s.api_key))
            )
            try:
                response = requests.get(url, headers=headers, auth=auth, timeout=s.api_timeout_seconds)
            except requests.RequestException as exc:
                raise ProviderError(f"Cannot reach API: {exc}") from exc
            self.last_raw_response = response.text[:3000]
            if response.status_code != 200:
                raise ProviderError(f"API returned HTTP {response.status_code}: {response.text[:300]}")
            try:
                payload = response.json()
            except ValueError as exc:
                raise ProviderError("API did not return JSON.") from exc

            for item in self._find_list(payload):
                if not isinstance(item, dict):
                    continue
                records.append({
                    "code": item.get(s.json_code_field, ""),
                    "time": item.get(s.json_time_field, ""),
                    "direction": item.get(s.json_direction_field, "") if s.json_direction_field else "",
                    "serial": str(item.get(s.json_serial_field, "") or serial) if s.json_serial_field else serial,
                    "raw": str(item)[:500],
                })
        return records


PROVIDERS = {
    "ESSL_SOAP": EsslSoapProvider,
    "JSON_REST": JsonRestProvider,
}


def get_provider(settings):
    cls = PROVIDERS.get(settings.provider)
    if cls is None:
        raise ProviderError("No vendor API is configured (Biometric page > Provider).")
    return cls(settings)


def run_sync(date_from=None, date_to=None, triggered_by="schedule"):
    """
    Pull punches from the configured vendor API, store them and rebuild
    attendance. Always records a PunchSyncRun. Returns the run.
    """
    from django.utils import timezone

    from app.models import BiometricSettings, PunchSyncRun

    from .punches import build_attendance, link_unmatched_punches, store_punches

    settings = BiometricSettings.get_solo()
    today = timezone.localdate()
    date_to = date_to or today
    date_from = date_from or (today - timedelta(days=settings.sync_lookback_days))

    run = PunchSyncRun.objects.create(source=settings.provider, triggered_by=triggered_by)
    try:
        provider = get_provider(settings)
        records = provider.fetch(date_from, date_to)
        stored = store_punches(records, source="API_PULL")
        link_unmatched_punches()
        updated = 0
        if settings.auto_build_attendance:
            updated = build_attendance(date_from, min(date_to, today), settings=settings)

        run.ok = True
        run.fetched = stored["received"]
        run.new_punches = stored["new"]
        run.attendance_updated = updated
        run.message = (
            f"{date_from:%d-%m-%Y} to {date_to:%d-%m-%Y}: {stored['received']} punches "
            f"received, {stored['new']} new, {stored['duplicates']} already stored, "
            f"{stored['invalid']} unreadable; {updated} attendance days updated."
        )
    except Exception as exc:  # noqa: BLE001 - recorded for HR to see
        run.ok = False
        run.message = str(exc)[:2000]

    run.finished_at = timezone.now()
    run.save()

    settings.last_sync_at = run.finished_at
    settings.last_sync_ok = run.ok
    settings.last_sync_message = run.message
    settings.save(update_fields=["last_sync_at", "last_sync_ok", "last_sync_message"])
    return run
