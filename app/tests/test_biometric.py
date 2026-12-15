"""
Biometric integration tests (no real eSSL server needed - HTTP is mocked).
Run: python manage.py test app
"""

from datetime import date, time, timedelta
from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from app.models import (
    Attendance,
    BiometricDevice,
    BiometricSettings,
    Employee,
    HRPolicy,
    Location,
    PunchLog,
    ShiftRule,
)
from app.roles import ensure_roles
from app.services.biometric.providers import EsslSoapProvider, run_sync
from app.services.biometric.punches import build_attendance, store_punches

YESTERDAY = timezone.localdate() - timedelta(days=1)


def soap_reply(lines):
    data = "\n".join(lines)
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
        '<GetTransactionsLogResponse xmlns="http://tempuri.org/">'
        "<GetTransactionsLogResult>true</GetTransactionsLogResult>"
        f"<strDataList>{data}</strDataList>"
        "</GetTransactionsLogResponse></soap:Body></soap:Envelope>"
    )


class FakeResponse:
    def __init__(self, text, status=200, json_data=None):
        self.text = text
        self.content = text.encode()
        self.status_code = status
        self._json = json_data

    def json(self):
        return self._json


class BioBase(TestCase):
    def setUp(self):
        ensure_roles()
        HRPolicy.get_solo()
        self.loc = Location.objects.create(name="Branch E")
        self.shift = ShiftRule.objects.create(
            code="GS", name="General", shift_start=time(10, 0), shift_end=time(19, 0),
            required_hours=9, concession_minutes=15, weekly_off_day=6, weekly_off_is_fixed=False,
        )
        self.emp = Employee.objects.create(
            emp_id="100", name="Vijay", joining_date=date(2024, 1, 1), mobile_number="1",
            ctc_pm=Decimal("30000"), designation="Store Manager",
            location=self.loc, shift_rule=self.shift,
        )
        self.other = Employee.objects.create(
            emp_id="101", name="Asha", joining_date=date(2024, 1, 1), mobile_number="1",
            ctc_pm=Decimal("20000"), designation="Cashier",
            location=self.loc, shift_rule=self.shift,
        )
        self.settings = BiometricSettings.get_solo()
        self.device = BiometricDevice.objects.create(
            serial_number="CEXJ123", name="Branch E", location=self.loc,
        )

    def ts(self, d, hhmm):
        return f"{d:%Y-%m-%d} {hhmm}:00"


class ParserTests(BioBase):
    def test_parse_tab_lines(self):
        rows = EsslSoapProvider.parse_data_list("100\t2026-10-12 09:58:00\tin\n101\t2026-10-12 10:20:11\t")
        self.assertEqual(rows[0]["code"], "100")
        self.assertEqual(rows[1]["time"], "2026-10-12 10:20:11")

    def test_leading_zero_code_matches(self):
        result = store_punches([{"code": "0100", "time": self.ts(YESTERDAY, "10:00")}], source="API_PULL")
        self.assertEqual(result["new"], 1)
        self.assertEqual(PunchLog.objects.get().employee, self.emp)

    def test_duplicates_ignored(self):
        rec = {"code": "100", "time": self.ts(YESTERDAY, "10:00"), "serial": "CEXJ123"}
        store_punches([rec], source="API_PULL")
        result = store_punches([rec], source="API_PULL")
        self.assertEqual(result["duplicates"], 1)


class BuildAttendanceTests(BioBase):
    def test_in_out_and_missing_punch_and_absent(self):
        store_punches([
            {"code": "100", "time": self.ts(YESTERDAY, "10:05"), "serial": "CEXJ123"},
            {"code": "100", "time": self.ts(YESTERDAY, "10:06"), "serial": "CEXJ123"},  # double tap
            {"code": "100", "time": self.ts(YESTERDAY, "19:10"), "serial": "CEXJ123"},
        ], source="API_PULL")
        build_attendance(YESTERDAY, YESTERDAY)

        a = Attendance.objects.get(employee=self.emp, attendance_date=YESTERDAY)
        self.assertEqual(a.status, "P")
        self.assertEqual(a.in_time, time(10, 5))
        self.assertEqual(a.out_time, time(19, 10))
        self.assertEqual(a.source, "PUNCH")
        self.assertEqual(a.punch_count, 2)

        # Asha is at a location with a device but never punched -> Absent
        b = Attendance.objects.get(employee=self.other, attendance_date=YESTERDAY)
        self.assertEqual(b.status, "A")

    def test_single_punch_half_day(self):
        store_punches([{"code": "100", "time": self.ts(YESTERDAY, "10:00")}], source="API_PULL")
        build_attendance(YESTERDAY, YESTERDAY)
        a = Attendance.objects.get(employee=self.emp, attendance_date=YESTERDAY)
        self.assertEqual(a.status, "HD")
        self.assertTrue(a.missing_punch)

    def test_manual_and_excel_records_protected(self):
        Attendance.objects.create(
            employee=self.other, attendance_date=YESTERDAY, status="P",
            source="EXCEL", in_time=time(10, 0), out_time=time(19, 0),
        )
        Attendance.objects.create(
            employee=self.emp, attendance_date=YESTERDAY, status="L", manual_override=True,
        )
        store_punches([{"code": "100", "time": self.ts(YESTERDAY, "10:00")}], source="API_PULL")
        build_attendance(YESTERDAY, YESTERDAY)
        self.assertEqual(Attendance.objects.get(employee=self.emp, attendance_date=YESTERDAY).status, "L")
        self.assertEqual(Attendance.objects.get(employee=self.other, attendance_date=YESTERDAY).status, "P")

    def test_night_shift_out_next_morning(self):
        night = ShiftRule.objects.create(
            code="NS", name="Night", shift_start=time(22, 0), shift_end=time(6, 0),
            required_hours=8, weekly_off_is_fixed=False,
        )
        self.emp.shift_rule = night
        self.emp.save()
        day = YESTERDAY - timedelta(days=1)
        store_punches([
            {"code": "100", "time": self.ts(day, "21:55")},
            {"code": "100", "time": self.ts(YESTERDAY, "06:05")},
        ], source="API_PULL")
        build_attendance(day, YESTERDAY)
        a = Attendance.objects.get(employee=self.emp, attendance_date=day)
        self.assertEqual(a.status, "P")
        self.assertEqual(a.out_time, time(6, 5))


class EsslApiTests(BioBase):
    def test_sync_with_mocked_essl_server(self):
        self.settings.provider = "ESSL_SOAP"
        self.settings.api_url = "http://essl.local:81/iclock/WebAPIService.asmx"
        self.settings.api_username = "api"
        self.settings.save()

        reply = soap_reply([
            f"100\t{self.ts(YESTERDAY, '09:59')}\tin",
            f"100\t{self.ts(YESTERDAY, '19:02')}\tout",
            f"999\t{self.ts(YESTERDAY, '10:00')}\tin",
        ])
        with mock.patch("app.services.biometric.providers.requests.post",
                        return_value=FakeResponse(reply)) as post, \
                override_settings(BIOMETRIC_API_PASSWORD="secret"):
            run = run_sync(YESTERDAY, YESTERDAY, triggered_by="test")

        self.assertTrue(run.ok, run.message)
        body = post.call_args.kwargs["data"].decode()
        self.assertIn("<SerialNumber>CEXJ123</SerialNumber>", body)
        self.assertIn("<UserPassword>secret</UserPassword>", body)
        self.assertEqual(run.new_punches, 3)
        self.assertEqual(PunchLog.objects.filter(employee__isnull=True).count(), 1)  # code 999
        self.assertEqual(Attendance.objects.get(employee=self.emp, attendance_date=YESTERDAY).status, "P")

    def test_sync_failure_is_recorded(self):
        self.settings.provider = "ESSL_SOAP"
        self.settings.api_url = "http://essl.local/iclock/WebAPIService.asmx"
        self.settings.save()
        with mock.patch("app.services.biometric.providers.requests.post",
                        return_value=FakeResponse("Server Error", status=500)):
            run = run_sync(YESTERDAY, YESTERDAY)
        self.assertFalse(run.ok)
        self.assertIn("HTTP 500", run.message)

    def test_json_rest_provider(self):
        self.settings.provider = "JSON_REST"
        self.settings.api_url = "https://api.example.com/att?AppKey={api_key}&StartDate={from}&EndDate={to}"
        self.settings.api_date_format = "%d/%m/%Y"
        self.settings.save()
        payload = {"data": [
            {"EmployeeCode": "100", "LogDate": f"{YESTERDAY:%m/%d/%Y} 10:01:00 AM", "Direction": "in",
             "SerialNumber": "CEXJ123"},
            {"EmployeeCode": "100", "LogDate": f"{YESTERDAY:%m/%d/%Y} 7:30:00 PM", "Direction": "out",
             "SerialNumber": "CEXJ123"},
        ]}
        with mock.patch("app.services.biometric.providers.requests.get",
                        return_value=FakeResponse("{}", json_data=payload)) as get:
            with override_settings(BIOMETRIC_API_KEY="K"):
                run = run_sync(YESTERDAY, YESTERDAY)
        self.assertTrue(run.ok, run.message)
        self.assertIn("AppKey=K", get.call_args.args[0])
        a = Attendance.objects.get(employee=self.emp, attendance_date=YESTERDAY)
        self.assertEqual((a.in_time, a.out_time), (time(10, 1), time(19, 30)))


@override_settings(BIOMETRIC_INBOUND_API_KEY="test-inbound-key-1234567890")
class PushAndRestApiTests(BioBase):
    def test_adms_push_new_device_pending_then_approved(self):
        self.settings.adms_enabled = True
        self.settings.save()

        r = self.client.get("/iclock/cdata?SN=NEWDEV1&options=all&pushver=2.4.1")
        self.assertContains(r, "GET OPTION FROM: NEWDEV1")

        body = f"100\t{self.ts(YESTERDAY, '10:00')}\t0\t1\t0\n100\t{self.ts(YESTERDAY, '19:00')}\t1\t1\t0\n"
        r = self.client.post("/iclock/cdata?SN=NEWDEV1&table=ATTLOG", data=body, content_type="text/plain")
        self.assertEqual(r.content.decode(), "OK: 2")

        device = BiometricDevice.objects.get(serial_number="NEWDEV1")
        self.assertFalse(device.is_approved)
        self.assertFalse(Attendance.objects.filter(employee=self.emp, source="PUNCH").exists())

        device.is_approved = True
        device.save()
        build_attendance(YESTERDAY, YESTERDAY)
        a = Attendance.objects.get(employee=self.emp, attendance_date=YESTERDAY)
        self.assertEqual(a.status, "P")

    def test_adms_disabled(self):
        r = self.client.post("/iclock/cdata?SN=X&table=ATTLOG", data="", content_type="text/plain")
        self.assertEqual(r.status_code, 403)

    def test_rest_api_requires_key(self):
        self.settings.inbound_api_enabled = True
        self.settings.save()
        r = self.client.post("/api/v1/punches/", data="[]", content_type="application/json")
        self.assertEqual(r.status_code, 401)

    def test_rest_api_push_and_read(self):
        self.settings.inbound_api_enabled = True
        self.settings.save()
        key = self.settings.inbound_api_key
        r = self.client.post(
            "/api/v1/punches/",
            data={"punches": [
                {"employee_code": "100", "punch_time": self.ts(YESTERDAY, "10:00"), "device_serial": "CEXJ123"},
                {"employee_code": "100", "punch_time": self.ts(YESTERDAY, "19:30"), "device_serial": "CEXJ123"},
            ]},
            content_type="application/json",
            HTTP_X_API_KEY=key,
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["new"], 2)

        r = self.client.get(f"/api/v1/attendance/?from={YESTERDAY}&to={YESTERDAY}&employee=100",
                            HTTP_AUTHORIZATION=f"Token {key}")
        data = r.json()
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["attendance"][0]["status"], "P")
        self.assertEqual(data["attendance"][0]["in_time"], "10:00")


class InboundKeyFromEnvTests(BioBase):
    @override_settings(BIOMETRIC_INBOUND_API_KEY="")
    def test_api_refused_when_key_not_configured(self):
        self.settings.inbound_api_enabled = True
        self.settings.save()
        r = self.client.get("/api/v1/attendance/", HTTP_X_API_KEY="")
        self.assertEqual(r.status_code, 503)

    @override_settings(BIOMETRIC_INBOUND_API_KEY="right-key-1234567890")
    def test_wrong_key_refused_and_key_not_in_database(self):
        self.settings.inbound_api_enabled = True
        self.settings.save()
        r = self.client.get("/api/v1/attendance/", HTTP_X_API_KEY="wrong-key")
        self.assertEqual(r.status_code, 401)
        field_names = {f.name for f in BiometricSettings._meta.get_fields()}
        self.assertFalse({"api_password", "api_key", "inbound_api_key"} & field_names)
