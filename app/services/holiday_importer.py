"""
Holiday calendar import / export.

Accepted file: CSV, XLSX or XLS with one holiday per row.

    Date        | Holiday Name   | Location            | Paid
    26-01-2026  | Republic Day   | All                 | Yes
    14-03-2026  | Holi           | Branch A, Branch B       | Yes
    20-10-2026  | Diwali         |                     |

* Date      - required. 26-01-2026, 26/01/2026, 2026-01-26, 26 Jan 2026 or an
              Excel date cell. Day comes first (Indian format).
* Holiday   - required. Column may be called Name / Holiday / Occasion / Festival.
* Location  - optional. Blank or "All" = every location. Several locations can
              be separated with commas; one holiday is created per location.
* Paid      - optional. Blank = Yes. Yes/No, Paid/Unpaid, 1/0.

A title row above the header (e.g. "Holiday List 2026") is ignored.
"""

import csv
import io
import os
from datetime import date, datetime, timedelta

import pandas as pd
from dateutil import parser as date_parser
from django.db import transaction

SUPPORTED_EXTENSIONS = (".csv", ".xlsx", ".xls")

COLUMN_ALIASES = {
    "date": {
        "date", "holiday date", "holidaydate", "holiday_date", "dt",
    },
    "name": {
        "name", "holiday", "holiday name", "holidayname", "holiday_name",
        "occasion", "festival", "description", "particulars", "event",
    },
    "location": {
        "location", "locations", "outlet", "outlets", "branch", "branches",
        "applicable to", "applicable location", "applicable locations",
        "location name", "store",
    },
    "paid": {
        "paid", "is paid", "is_paid", "ispaid", "paid holiday", "paid?",
        "paid / unpaid", "paid/unpaid",
    },
}

ALL_LOCATION_WORDS = {"", "all", "all locations", "all location", "*", "everyone",
                      "all outlets", "all branches", "common", "nan", "none", "-"}
TRUE_WORDS = {"", "yes", "y", "true", "1", "paid", "p", "nan", "none"}
FALSE_WORDS = {"no", "n", "false", "0", "unpaid", "u", "lop"}

TEMPLATE_HEADERS = ["Date", "Holiday Name", "Location", "Paid"]


class HolidayImportError(ValueError):
    """The file cannot be read at all (wrong type, no header, ...)."""


# ---------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------

def _norm(value):
    return " ".join(str(value).strip().lower().replace("\n", " ").split())


def _read_raw(uploaded_file):
    name = (getattr(uploaded_file, "name", "") or "").lower()
    ext = os.path.splitext(name)[1]
    if ext not in SUPPORTED_EXTENSIONS:
        raise HolidayImportError("Upload a CSV, XLSX or XLS file.")

    if hasattr(uploaded_file, "seek"):
        uploaded_file.seek(0)
    content = uploaded_file.read()

    try:
        if ext == ".csv":
            text = None
            for enc in ("utf-8-sig", "cp1252", "latin-1"):
                try:
                    text = content.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            # csv module copes with ragged rows (title lines, extra commas).
            lines = list(csv.reader(io.StringIO(text)))
            width = max((len(r) for r in lines), default=0)
            return pd.DataFrame([r + [""] * (width - len(r)) for r in lines], dtype=object)

        engine = "openpyxl" if ext == ".xlsx" else "xlrd"
        return pd.read_excel(io.BytesIO(content), header=None, dtype=object,
                             engine=engine)
    except ImportError as exc:
        raise HolidayImportError(
            f"A Python package is missing to read {ext} files: {exc}"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - show the reason to HR
        raise HolidayImportError(f"Could not read the file: {exc}") from exc


def _find_columns(raw):
    """Return (header_row_index, {field: column_index})."""
    for idx in range(min(len(raw), 15)):
        mapping = {}
        for col, cell in enumerate(raw.iloc[idx].tolist()):
            key = _norm(cell) if cell is not None else ""
            for field, aliases in COLUMN_ALIASES.items():
                if field not in mapping and key in aliases:
                    mapping[field] = col
        if "date" in mapping and "name" in mapping:
            return idx, mapping
    raise HolidayImportError(
        "Header row not found. The file needs at least a 'Date' and a "
        "'Holiday Name' column (download the template to see the format)."
    )


def parse_date_value(value, default_year=None):
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        return None if pd.isna(value) else value.date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        if pd.isna(value):
            return None
        if 20000 < value < 80000:  # Excel serial number
            return date(1899, 12, 30) + timedelta(days=int(value))
        return None

    text = str(value).strip()
    if not text or text.lower() in {"nan", "nat", "none"}:
        return None

    # ISO first (2026-01-26) so it is not read as day-first.
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        pass

    default = datetime(default_year or date.today().year, 1, 1)
    try:
        return date_parser.parse(text, dayfirst=True, default=default).date()
    except (ValueError, OverflowError):
        return None


def _parse_paid(value):
    key = _norm(value) if value is not None else ""
    if key in TRUE_WORDS:
        return True
    if key in FALSE_WORDS:
        return False
    return None


def _location_lookup():
    from app.models import Location

    lookup = {}
    for loc in Location.objects.all():
        lookup[_norm(loc.name)] = loc
        lookup[str(loc.pk)] = loc
    return lookup


def _parse_locations(value, lookup):
    """Return (list of Location-or-None, list of unknown names)."""
    text = "" if value is None else str(value).strip()
    if _norm(text) in ALL_LOCATION_WORDS:
        return [None], []

    found, unknown = [], []
    for part in text.replace(";", ",").split(","):
        key = _norm(part)
        if not key:
            continue
        if key in ALL_LOCATION_WORDS:
            return [None], []
        loc = lookup.get(key)
        if loc is None:
            unknown.append(part.strip())
        elif loc not in found:
            found.append(loc)
    return found, unknown


def parse_holiday_file(uploaded_file, default_year=None):
    """
    Read the file. Returns (rows, errors).

    rows   = [{"row": 3, "date": date, "name": str, "locations": [...], "is_paid": bool}]
    errors = ["Row 5: date 'abc' not understood", ...]
    """
    raw = _read_raw(uploaded_file)
    header_idx, cols = _find_columns(raw)
    lookup = _location_lookup()

    rows, errors = [], []

    def cell(series, field):
        col = cols.get(field)
        if col is None or col >= len(series):
            return None
        val = series[col]
        if val is None:
            return None
        try:
            if pd.isna(val):
                return None
        except (TypeError, ValueError):
            pass
        return val

    for idx in range(header_idx + 1, len(raw)):
        series = raw.iloc[idx].tolist()
        excel_row = idx + 1
        raw_date = cell(series, "date")
        raw_name = cell(series, "name")
        name = str(raw_name).strip() if raw_name is not None else ""

        if (raw_date is None or str(raw_date).strip() == "") and not name:
            continue  # blank line

        holiday_date = parse_date_value(raw_date, default_year)
        if holiday_date is None:
            errors.append(f"Row {excel_row}: date '{raw_date or ''}' not understood.")
            continue
        if not name:
            errors.append(f"Row {excel_row}: holiday name is empty.")
            continue

        locations, unknown = _parse_locations(cell(series, "location"), lookup)
        if unknown:
            errors.append(
                f"Row {excel_row} ({name}): unknown location "
                f"{', '.join(repr(u) for u in unknown)}. Add it under Locations "
                "first or correct the spelling."
            )
            continue

        paid_value = cell(series, "paid")
        is_paid = _parse_paid(paid_value)
        if is_paid is None:
            errors.append(
                f"Row {excel_row} ({name}): Paid value '{paid_value}' not "
                "understood - use Yes or No."
            )
            continue

        rows.append({
            "row": excel_row,
            "date": holiday_date,
            "name": name[:120],
            "locations": locations,
            "is_paid": is_paid,
        })

    return rows, errors


# ---------------------------------------------------------------------
# saving
# ---------------------------------------------------------------------

def find_existing(holiday_date, location):
    from app.models import Holiday

    qs = Holiday.objects.filter(holiday_date=holiday_date)
    if location is None:
        return qs.filter(location__isnull=True).first()
    return qs.filter(location=location).first()


@transaction.atomic
def save_holiday_rows(rows, update_existing=True):
    """
    Create / update holidays. Returns a dict with counts, messages and the
    set of dates that changed (for attendance recalculation).
    """
    from app.models import Holiday

    created = updated = unchanged = 0
    details = []
    dates = set()

    for item in rows:
        for location in item["locations"]:
            where = location.name if location else "All locations"
            existing = find_existing(item["date"], location)

            if existing is None:
                Holiday.objects.create(
                    holiday_date=item["date"],
                    name=item["name"],
                    location=location,
                    is_paid=item["is_paid"],
                )
                created += 1
                dates.add(item["date"])
                continue

            same = existing.name == item["name"] and existing.is_paid == item["is_paid"]
            if same:
                unchanged += 1
            elif update_existing:
                existing.name = item["name"]
                existing.is_paid = item["is_paid"]
                existing.save(update_fields=["name", "is_paid"])
                updated += 1
                dates.add(item["date"])
            else:
                unchanged += 1
                details.append(
                    f"Row {item['row']}: {item['date']:%d-%m-%Y} ({where}) already "
                    f"exists as '{existing.name}' - kept."
                )

    return {
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "details": details,
        "dates": dates,
    }


def recalculate_for_dates(dates):
    """Re-apply HR rules to attendance on these dates. Returns (checked, changed)."""
    from app.models import Attendance
    from app.services.hr_rules import recalculate_attendance

    if not dates:
        return 0, 0
    return recalculate_attendance(
        Attendance.objects.filter(attendance_date__in=list(dates))
    )


# ---------------------------------------------------------------------
# Excel files (template + export)
# ---------------------------------------------------------------------

def _styled_workbook(rows, locations):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Holidays"
    ws.append(TEMPLATE_HEADERS)
    for col in range(1, len(TEMPLATE_HEADERS) + 1):
        c = ws.cell(row=1, column=col)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="3D5A45")
        c.alignment = Alignment(vertical="center")

    for r in rows:
        ws.append(r)
    for row in ws.iter_rows(min_row=2, min_col=1, max_col=1):
        for c in row:
            c.number_format = "DD-MM-YYYY"

    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 32
    ws.column_dimensions["C"].width = 34
    ws.column_dimensions["D"].width = 8
    ws.freeze_panes = "A2"

    paid_dv = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    ws.add_data_validation(paid_dv)
    paid_dv.add("D2:D1000")

    info = wb.create_sheet("Locations")
    info.append(["Valid Location names (use in the Location column)"])
    info["A1"].font = Font(bold=True)
    info.append(["All  (blank also means all locations)"])
    for loc in locations:
        info.append([loc.name])
    info.append([])
    info.append(["Notes"])
    info.cell(row=info.max_row, column=1).font = Font(bold=True)
    for note in (
        "Date: 26-01-2026, 26/01/2026, 2026-01-26 or an Excel date (day first).",
        "Several locations: separate with commas, e.g. Branch A, Branch B",
        "Paid: Yes / No (blank = Yes).",
        "Same date + location already in BeeProton PeopleDesk = updated (if 'Update existing' is ticked).",
    ):
        info.append([note])
    info.column_dimensions["A"].width = 80

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def build_template_xlsx():
    from app.models import Location

    year = date.today().year
    sample = [
        [date(year, 1, 26), "Republic Day", "All", "Yes"],
        [date(year, 8, 15), "Independence Day", "All", "Yes"],
        [date(year, 10, 2), "Gandhi Jayanti", "", "Yes"],
    ]
    return _styled_workbook(sample, list(Location.objects.all()))


def build_export_xlsx(holidays):
    from app.models import Location

    rows = [
        [h.holiday_date, h.name, h.location.name if h.location_id else "All",
         "Yes" if h.is_paid else "No"]
        for h in holidays
    ]
    return _styled_workbook(rows, list(Location.objects.all()))
