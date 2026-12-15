"""
Attendance file import - open, publicly documented formats only.

BeeProton PeopleDesk does not read any vendor's private report layout.
It accepts two public formats and turns them into raw punches; the
attendance rules engine then decides every day exactly as it does for
punches pushed live by a device.

1. Punch-log sheet  (.csv, .xlsx, .xls) - one row per punch
   ----------------------------------------------------------------
       emp_id | date       | time  | direction | device
       E1001  | 2026-12-01 | 09:52 | IN        | HQ-GATE-1
       E1001  | 2026-12-01 | 18:07 | OUT       | HQ-GATE-1

   * emp_id     required. Also accepted: employee id, employee code,
                user id, pin, enroll no, ac-no, badge.
   * date+time  required - either two columns (date, time) or one
                date-time column (punch time, timestamp, datetime,
                check time, log time).
                Dates: 2026-12-01, 01-12-2026, 01/12/2026, 01 Dec 2026
                or an Excel date cell. Day comes first for dd-mm formats.
   * direction  optional. IN / OUT, I / O, Check-In / Check-Out, 0 / 1.
                Blank = first punch of the day is IN, last is OUT.
   * device     optional device serial number or name.

2. ZKTeco / eSSL ATTLOG  (.dat, .txt) - the raw attendance log that
   ZKTeco-protocol devices (ZKTeco, eSSL, and other rebrands) save to a
   USB stick as "<n>_attlog.dat" and send over the ADMS push protocol.
   ----------------------------------------------------------------
       PIN <TAB> YYYY-MM-DD HH:MM:SS <TAB> State <TAB> Verify <TAB> WorkCode <TAB> Reserved
       1001	2026-12-01 09:52:11	0	1	0	0

   State: 0 Check-In, 1 Check-Out, 2 Break-Out, 3 Break-In,
          4 OT-In, 5 OT-Out. Verify (finger/face/card) is ignored.

Every punch goes through services/biometric/punches.py:
store_punches() (duplicates are ignored, so the same file can be
uploaded twice) and build_attendance() (the HR policy engine).
"""

import csv

import os
import re
from datetime import date, datetime, time, timedelta

import pandas as pd

PUNCH_SHEET_EXTENSIONS = (".csv", ".xlsx", ".xls")
ATTLOG_EXTENSIONS = (".dat", ".txt")
SUPPORTED_EXTENSIONS = PUNCH_SHEET_EXTENSIONS + ATTLOG_EXTENSIONS

# ZKTeco ATTLOG state -> direction
ATTLOG_STATE = {"0": "IN", "1": "OUT", "2": "OUT", "3": "IN", "4": "IN", "5": "OUT"}

ATTLOG_LINE = re.compile(
    r"^\s*(?P<pin>[^\s,;]+)[\t ,;]+"
    r"(?P<when>\d{4}-\d{1,2}-\d{1,2}[ T]\d{1,2}:\d{2}(?::\d{2})?)"
    r"(?:[\t ,;]+(?P<state>\d+))?"
    r"(?:[\t ,;]+(?P<verify>\d+))?"
    r"(?:[\t ,;]+(?P<workcode>\S+))?"
)


def _key(text):
    """'Employee ID' / 'employee_id' / 'Emp-Id' -> 'employeeid'."""
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


COLUMN_ALIASES = {
    "code": {"empid", "employeeid", "employeecode", "empcode", "userid", "pin",
             "enrollno", "enrollnumber", "acno", "badge", "badgeno", "staffid", "code"},
    "datetime": {"punchtime", "punchdatetime", "timestamp", "datetime", "checktime",
                 "logtime", "logdatetime", "attendancetime", "recordtime"},
    "date": {"date", "punchdate", "logdate", "attendancedate", "day"},
    "time": {"time", "clocktime", "intime", "hhmm"},
    "direction": {"direction", "inout", "type", "state", "punchtype", "punchstate",
                  "status", "checktype", "io"},
    "device": {"device", "deviceserial", "serial", "serialno", "sn", "terminal",
               "machine", "devicename", "deviceid"},
}

DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y",
                "%d %b %Y", "%d-%b-%Y", "%d %B %Y")
TIME_FORMATS = ("%H:%M:%S", "%H:%M", "%I:%M %p", "%I:%M:%S %p", "%H.%M")


# ---------------------------------------------------------------------
# Small value parsers
# ---------------------------------------------------------------------

def _blank(value):
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip() == ""


def _parse_date(value):
    if _blank(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and 20000 < float(value) < 80000:
        # Excel serial date
        return (datetime(1899, 12, 30) + timedelta(days=float(value))).date()
    text = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_time(value):
    if _blank(value):
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.time().replace(microsecond=0)
    if isinstance(value, time):
        return value.replace(microsecond=0)
    if isinstance(value, (int, float)) and 0 <= float(value) < 1:
        seconds = int(round(float(value) * 86400))
        return time(seconds // 3600 % 24, seconds // 60 % 60, seconds % 60)
    text = str(value).strip().upper()
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    return None


def _parse_datetime(value):
    if _blank(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime().replace(microsecond=0)
    if isinstance(value, datetime):
        return value.replace(microsecond=0)
    text = str(value).strip().replace("T", " ")
    parts = text.split()
    if len(parts) >= 2:
        day = _parse_date(parts[0])
        clock = _parse_time(" ".join(parts[1:]))
        if day and clock:
            return datetime.combine(day, clock)
    return None


def _direction(value):
    word = re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
    if word in {"IN", "I", "0", "CHECKIN", "CIN", "3", "4", "ENTRY"}:
        return "IN"
    if word in {"OUT", "O", "1", "CHECKOUT", "COUT", "2", "5", "EXIT"}:
        return "OUT"
    return ""


def _code(value):
    if _blank(value):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


# ---------------------------------------------------------------------
# Format readers
# ---------------------------------------------------------------------

def parse_attlog_text(text):
    """ZKTeco / eSSL ATTLOG lines -> (records, problems)."""
    records, problems = [], []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        m = ATTLOG_LINE.match(line)
        if not m:
            if len(problems) < 50:
                problems.append(f"Line {number}: not an ATTLOG line ({line.strip()[:40]!r}).")
            continue
        when = _parse_datetime(m.group("when"))
        if when is None:
            problems.append(f"Line {number}: invalid date/time.")
            continue
        records.append({
            "code": m.group("pin"),
            "time": when,
            "direction": ATTLOG_STATE.get(m.group("state") or "", ""),
            "serial": "",
            "raw": line.strip()[:200],
        })
    return records, problems


def _read_text(path):
    with open(path, "rb") as fh:
        data = fh.read()
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = data.decode(encoding)
            if "\x00" not in text:
                return text
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _looks_like_attlog(text):
    lines = [ln for ln in text.splitlines() if ln.strip()][:5]
    return bool(lines) and all(ATTLOG_LINE.match(ln) for ln in lines)


def _read_sheet(path):
    """First sheet / CSV as a header-less DataFrame of raw values."""
    lower = path.lower()
    if lower.endswith(".csv"):
        text = _read_text(path)
        lines = [ln for ln in text.splitlines() if ln.strip()]
        # pick the delimiter used most consistently (a title row may come first)
        def score(sep):
            counts = [ln.count(sep) for ln in lines[:30]]
            return max(set(counts), key=counts.count) if counts else 0
        sep = max((",", ";", "\t", "|"), key=score)
        rows = list(csv.reader(lines, delimiter=sep))
        width = max((len(r) for r in rows), default=0)
        return pd.DataFrame([r + [""] * (width - len(r)) for r in rows], dtype=object)
    engine = "xlrd" if lower.endswith(".xls") else "openpyxl"
    return pd.read_excel(path, header=None, engine=engine)


def _find_columns(frame):
    """Locate the header row (within the first 15 rows) and map columns."""
    for row_index in range(min(15, len(frame))):
        found = {}
        for col_index, cell in enumerate(frame.iloc[row_index].tolist()):
            key = _key(cell)
            if not key:
                continue
            for field, aliases in COLUMN_ALIASES.items():
                if field not in found and key in aliases:
                    found[field] = col_index
                    break
        has_time = "datetime" in found or ("date" in found and "time" in found)
        if "code" in found and has_time:
            return row_index, found
        # a single "date" column that actually holds date + time
        if "code" in found and "date" in found:
            return row_index, found
    return None, {}


def parse_punch_sheet(path):
    """Punch-log CSV / Excel -> (records, problems)."""
    frame = _read_sheet(path)
    if frame.empty:
        raise ValueError("The file is empty.")

    header_row, cols = _find_columns(frame)
    if header_row is None:
        raise ValueError(
            "Could not find the columns. A punch-log file needs a header row with "
            "emp_id and either date + time or one date-time column. "
            "Download the sample file from the import page."
        )

    records, problems = [], []
    for index in range(header_row + 1, len(frame)):
        row = frame.iloc[index].tolist()
        line_no = index + 1
        code = _code(row[cols["code"]])
        if not code:
            continue
        when = None
        if "datetime" in cols:
            when = _parse_datetime(row[cols["datetime"]])
        if when is None and "date" in cols:
            day_value = row[cols["date"]]
            if "time" not in cols and "datetime" in cols:
                # "Date" + "Punch Time" where the second column holds only the time
                day, clock = _parse_date(day_value), _parse_time(row[cols["datetime"]])
                when = datetime.combine(day, clock) if day and clock else None
            elif "time" in cols:
                day, clock = _parse_date(day_value), _parse_time(row[cols["time"]])
                when = datetime.combine(day, clock) if day and clock else None
            if when is None:
                when = _parse_datetime(day_value)
        if when is None:
            if len(problems) < 50:
                problems.append(f"Row {line_no} ({code}): date/time could not be read.")
            continue
        records.append({
            "code": code,
            "time": when,
            "direction": _direction(row[cols["direction"]]) if "direction" in cols else "",
            "serial": _code(row[cols["device"]])[:50] if "device" in cols else "",
            "raw": ",".join(str(v) for v in row if not _blank(v))[:200],
        })
    return records, problems


def parse_attendance_file(path):
    """Any supported file -> (records, problems, format label)."""
    lower = path.lower()
    ext = os.path.splitext(lower)[1]
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError("Use a punch-log .csv / .xlsx / .xls file or a ZKTeco / eSSL ATTLOG .dat file.")
    if ext in ATTLOG_EXTENSIONS:
        records, problems = parse_attlog_text(_read_text(path))
        return records, problems, "ZKTeco / eSSL ATTLOG"
    if ext == ".csv":
        text = _read_text(path)
        if _looks_like_attlog(text):
            records, problems = parse_attlog_text(text)
            return records, problems, "ZKTeco / eSSL ATTLOG"
    records, problems = parse_punch_sheet(path)
    return records, problems, "Punch-log sheet"


# ---------------------------------------------------------------------
# Import job
# ---------------------------------------------------------------------

def import_attendance_file(import_job, policy=None) -> dict:
    """
    Store the file's punches and rebuild attendance for the employee-days
    they touch. Days HR corrected by hand are never overwritten
    (build_attendance respects manual_override).
    """
    from collections import Counter, defaultdict

    from app.models import BiometricSettings, PunchLog
    from app.services.biometric.punches import (
        EmployeeMatcher,
        build_attendance,
        store_punches,
    )
    from app.storage import decrypted_copy

    with decrypted_copy(import_job.file) as plain_path:
        # the temporary copy keeps the uploaded file's extension
        records, problems, label = parse_attendance_file(plain_path)

    if not records:
        raise ValueError("No punches found in the file. " + (problems[0] if problems else ""))

    matcher = EmployeeMatcher()
    unknown = Counter(r["code"] for r in records if not matcher.match(r["code"]))

    result = store_punches(records, source=PunchLog.Source.FILE)

    settings = BiometricSettings.get_solo()
    by_employee = defaultdict(set)
    for emp_pk, day in result["affected"]:
        by_employee[emp_pk].add(day)
    days_built = 0
    for emp_pk, days in by_employee.items():
        days_built += build_attendance(min(days), max(days), employee_ids=[emp_pk],
                                       settings=settings, policy=policy)

    months = Counter((r["time"].year, r["time"].month) for r in records)
    report_year, report_month = months.most_common(1)[0][0]

    details = [f"Format: {label}. {len(records)} punch(es) read, {result['new']} new, "
               f"{result['duplicates']} already stored, {days_built} attendance day(s) updated."]
    if unknown:
        details.append(
            f"{len(unknown)} employee code(s) are not in BeeProton PeopleDesk yet "
            f"({sum(unknown.values())} punches kept and linked automatically once the "
            "employee is added): " + ", ".join(sorted(unknown, key=lambda c: (len(c), c))[:40])
        )
    details.extend(problems)

    return {
        "total_rows": len(records) + len(problems),
        "imported_rows": result["new"],
        "skipped_rows": result["duplicates"] + result["invalid"] + len(problems),
        "days_built": days_built,
        "format": label,
        "report_month": report_month,
        "report_year": report_year,
        "details": details,
    }
