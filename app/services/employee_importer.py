import os
from datetime import datetime

import pandas as pd


SUPPORTED_EXCEL_EXTENSIONS = (
    ".xls",
    ".xlsx",
)


def _load_employee_sheets(file_path):
    """
    Load Excel file and return list of dataframes.
    """
    if not file_path:
        raise ValueError(
            "The employee file path is empty."
        )

    if not os.path.exists(file_path):
        raise FileNotFoundError(
            f"Employee file not found at: {file_path}"
        )

    lower_path = file_path.lower()

    if lower_path.endswith(".xls"):
        engine = "xlrd"

    elif lower_path.endswith(".xlsx"):
        engine = "openpyxl"

    else:
        raise ValueError(
            "Unsupported file type. "
            "Only XLS and XLSX files are allowed."
        )

    try:
        excel_file = pd.ExcelFile(
            file_path,
            engine=engine,
        )

    except ImportError as exc:
        package_name = (
            "xlrd"
            if lower_path.endswith(".xls")
            else "openpyxl"
        )

        raise ImportError(
            f"Package '{package_name}' is required to read "
            f"'{os.path.basename(file_path)}'. "
            f"Install it using: "
            f"python -m pip install {package_name}. "
            f"Original error: {exc}"
        ) from exc

    except Exception as exc:
        raise ValueError(
            f"Could not open "
            f"'{os.path.basename(file_path)}' as Excel. "
            f"Original error "
            f"({type(exc).__name__}): {exc}"
        ) from exc

    try:
        sheets = []

        for sheet_name in excel_file.sheet_names:
            # Read with na_filter=False to treat "N/A" as string, not NaN
            dataframe = pd.read_excel(
                excel_file,
                sheet_name=sheet_name,
                header=0,
                na_filter=False,
                keep_default_na=False,
            )

            sheets.append(dataframe)

        return sheets

    except Exception as exc:
        raise ValueError(
            "The Excel file opened, but its sheets could "
            "not be read. "
            f"Original error "
            f"({type(exc).__name__}): {exc}"
        ) from exc


def _normalize_column_name(col):
    """
    Normalize column name: lowercase, strip whitespace, replace spaces with underscores.
    """
    if col is None:
        return ""

    col_str = str(col).strip().lower()
    col_str = col_str.replace(" ", "_").replace("-", "_")

    return col_str


def parse_employee_file(file_path):
    """
    Parse employee Excel file and return list of dictionaries.

    Expected columns (exact match to model fields):
        emp_id, name, joining_date, mobile_number, designation,
        ctc_pm, location_id, shift_rule_id, date_of_birth,
        emergency_contact_number, current_address, permanent_address,
        yearly_bonus, is_active

    Returns:
        List of dicts with employee data
    """
    sheets = _load_employee_sheets(file_path)

    if not sheets:
        raise ValueError(
            "No sheets found in the employee file."
        )

    dataframe = sheets[0]

    if dataframe.empty:
        raise ValueError(
            "The first sheet in the employee file is empty."
        )

    # Replace various "empty" values with empty strings
    dataframe = dataframe.replace("N/A", "")
    dataframe = dataframe.replace("n/a", "")
    dataframe = dataframe.replace("NA", "")
    dataframe = dataframe.replace("null", "")
    dataframe = dataframe.replace("NULL", "")
    dataframe = dataframe.replace("None", "")
    dataframe = dataframe.replace("not applicable", "")
    dataframe = dataframe.replace("Not Applicable", "")
    dataframe = dataframe.replace("NOT APPLICABLE", "")
    dataframe = dataframe.replace("Not applicable", "")
    dataframe = dataframe.replace("nan", "")
    dataframe = dataframe.replace("NaN", "")
    dataframe = dataframe.replace("NAN", "")

    # Normalize column names
    normalized_columns = {
        _normalize_column_name(col): col
        for col in dataframe.columns
    }

    # Map expected column names to actual column names
    # Supports both: location/location_id and shift_rule/shift_rule_id
    column_mapping = {}

    expected_columns = {
        "emp_id": ["emp_id", "employee_id", "empid", "employeeid", "id"],
        "name": ["name", "employee_name", "employeename", "full_name", "fullname"],
        "joining_date": [
            "joining_date",
            "joiningdate",
            "date_of_joining",
            "dateofjoining",
            "join_date",
            "joindate",
        ],
        "mobile_number": [
            "mobile_number",
            "mobilenumber",
            "mobile",
            "phone",
            "phone_number",
            "phonenumber",
        ],
        "designation": ["designation", "title", "job_title", "jobtitle", "position"],
        "ctc_pm": ["ctc_pm", "ctcpm", "ctc", "salary", "monthly_ctc", "monthlyctc"],
        "location_id": ["location_id", "locationid", "location"],
        "shift_rule_id": [
            "shift_rule_id",
            "shiftruleid",
            "shift_rule",
            "shiftrule",
            "shift",
            "shift_code",
            "shiftcode",
        ],
        "date_of_birth": [
            "date_of_birth",
            "dateofbirth",
            "dob",
            "birth_date",
            "birthdate",
        ],
        "emergency_contact_number": [
            "emergency_contact_number",
            "emergencycontactnumber",
            "emergency_contact",
            "emergencycontact",
        ],
        "current_address": [
            "current_address",
            "currentaddress",
            "address",
            "present_address",
            "presentaddress",
        ],
        "permanent_address": [
            "permanent_address",
            "permanentaddress",
            "perm_address",
            "permaddress",
        ],
        "yearly_bonus": [
            "yearly_bonus",
            "yearlybonus",
            "annual_bonus",
            "annualbonus",
            "bonus",
        ],
        "is_active": ["is_active", "isactive", "active", "status"],
    }

    for expected, variations in expected_columns.items():
        for variation in variations:
            if variation in normalized_columns:
                column_mapping[expected] = normalized_columns[variation]
                break

    # Check required columns - mobile_number is optional
    required_columns = {
        "emp_id",
        "name",
        "joining_date",
        # "mobile_number",  # Made optional
        "designation",
    }

    missing_columns = required_columns - set(column_mapping.keys())

    if missing_columns:
        actual_columns = list(dataframe.columns)

        raise ValueError(
            f"Missing required columns: {', '.join(missing_columns)}. "
            f"Found columns: {actual_columns}. "
            f"Expected columns: emp_id, name, joining_date, mobile_number, designation."
        )

    records = []

    for row_index, row in dataframe.iterrows():
        try:
            # Parse emp_id
            emp_id_col = column_mapping.get("emp_id")
            emp_id_raw = row.get(emp_id_col)

            if emp_id_raw is None or emp_id_raw == "":
                continue

            emp_id = str(emp_id_raw).strip()

            if not emp_id:
                continue

            # Parse joining date (supports YYYY-MM-DD, DD-MM-YYYY, DD.MM.YYYY, MM/DD/YYYY)
            joining_date_col = column_mapping.get("joining_date")
            joining_date_raw = row.get(joining_date_col)

            if isinstance(joining_date_raw, pd.Timestamp):
                joining_date = joining_date_raw.date()

            elif isinstance(joining_date_raw, datetime):
                joining_date = joining_date_raw.date()

            elif joining_date_raw:
                try:
                    joining_date = datetime.strptime(
                        str(joining_date_raw).strip(),
                        "%Y-%m-%d",
                    ).date()

                except ValueError:
                    try:
                        joining_date = datetime.strptime(
                            str(joining_date_raw).strip(),
                            "%d-%m-%Y",
                        ).date()

                    except ValueError:
                        try:
                            joining_date = datetime.strptime(
                                str(joining_date_raw).strip(),
                                "%d.%m.%Y",
                            ).date()

                        except ValueError:
                            try:
                                joining_date = datetime.strptime(
                                    str(joining_date_raw).strip(),
                                    "%m/%d/%Y",
                                ).date()

                            except ValueError:
                                continue
            else:
                continue

            # Parse name
            name_col = column_mapping.get("name")
            name = str(row.get(name_col, "")).strip()

            if not name:
                continue

            # Parse mobile number (now optional)
            mobile_col = column_mapping.get("mobile_number")
            mobile_number_raw = row.get(mobile_col)

            if mobile_number_raw is None or mobile_number_raw == "" or mobile_number_raw == "nan":
                mobile_number = ""
            else:
                mobile_number = str(mobile_number_raw).strip()
                # Remove trailing ".0" from numbers
                if mobile_number.endswith(".0"):
                    mobile_number = mobile_number[:-2]

            # Parse designation
            designation_col = column_mapping.get("designation")
            designation = str(row.get(designation_col, "")).strip()

            if not designation:
                continue

            # Parse optional fields
            ctc_pm_col = column_mapping.get("ctc_pm")
            ctc_pm_raw = row.get(ctc_pm_col, 0)

            try:
                ctc_pm = float(str(ctc_pm_raw).replace(",", ""))

            except (ValueError, TypeError):
                ctc_pm = 0

            yearly_bonus_col = column_mapping.get("yearly_bonus")
            yearly_bonus_raw = row.get(yearly_bonus_col, 0)

            try:
                yearly_bonus = float(str(yearly_bonus_raw).replace(",", ""))

            except (ValueError, TypeError):
                yearly_bonus = 0

            is_active_col = column_mapping.get("is_active")
            is_active_raw = row.get(is_active_col, True)

            if isinstance(is_active_raw, bool):
                is_active = is_active_raw

            else:
                is_active_str = str(is_active_raw).strip().lower()

                is_active = is_active_str in {
                    "true",
                    "1",
                    "yes",
                    "y",
                    "active",
                }

            # Parse date of birth (supports YYYY-MM-DD, DD-MM-YYYY, DD.MM.YYYY)
            date_of_birth_col = column_mapping.get("date_of_birth")
            date_of_birth_raw = row.get(date_of_birth_col)

            if isinstance(date_of_birth_raw, pd.Timestamp):
                date_of_birth = date_of_birth_raw.date()

            elif isinstance(date_of_birth_raw, datetime):
                date_of_birth = date_of_birth_raw.date()

            elif date_of_birth_raw:
                try:
                    date_of_birth = datetime.strptime(
                        str(date_of_birth_raw).strip(),
                        "%Y-%m-%d",
                    ).date()

                except ValueError:
                    try:
                        date_of_birth = datetime.strptime(
                            str(date_of_birth_raw).strip(),
                            "%d-%m-%Y",
                        ).date()

                    except ValueError:
                        try:
                            date_of_birth = datetime.strptime(
                                str(date_of_birth_raw).strip(),
                                "%d.%m.%Y",
                            ).date()

                        except ValueError:
                            date_of_birth = None
            else:
                date_of_birth = None

            # Parse location_id (foreign key ID or name)
            location_id_col = column_mapping.get("location_id")
            location_id_raw = row.get(location_id_col)

            if location_id_raw is not None and location_id_raw != "":
                location_id = str(location_id_raw).strip() or None
            else:
                location_id = None

            # Parse shift_rule_id (foreign key ID or code)
            shift_rule_id_col = column_mapping.get("shift_rule_id")
            shift_rule_id_raw = row.get(shift_rule_id_col)

            if shift_rule_id_raw is not None and shift_rule_id_raw != "":
                shift_rule_id = str(shift_rule_id_raw).strip() or None
            else:
                shift_rule_id = None

            # Parse other optional fields
            emergency_contact_col = column_mapping.get("emergency_contact_number")
            emergency_contact_raw = row.get(emergency_contact_col)

            if emergency_contact_raw is None or emergency_contact_raw == "":
                emergency_contact = ""
            else:
                emergency_contact = str(emergency_contact_raw).strip()

            current_address_col = column_mapping.get("current_address")
            current_address_raw = row.get(current_address_col)

            if current_address_raw is None or current_address_raw == "":
                current_address = ""
            else:
                current_address = str(current_address_raw).strip()

            permanent_address_col = column_mapping.get("permanent_address")
            permanent_address_raw = row.get(permanent_address_col)

            if permanent_address_raw is None or permanent_address_raw == "":
                permanent_address = ""
            else:
                permanent_address = str(permanent_address_raw).strip()

            records.append(
                {
                    "emp_id": emp_id,
                    "name": name,
                    "joining_date": joining_date,
                    "mobile_number": mobile_number,
                    "emergency_contact_number": emergency_contact,
                    "ctc_pm": ctc_pm,
                    "designation": designation,
                    "location_id": location_id,
                    "shift_rule_id": shift_rule_id,
                    "date_of_birth": date_of_birth,
                    "current_address": current_address,
                    "permanent_address": permanent_address,
                    "yearly_bonus": yearly_bonus,
                    "is_active": is_active,
                }
            )

        except Exception:
            continue

    if not records:
        actual_columns = list(dataframe.columns)

        raise ValueError(
            f"No valid employee rows found in the file. "
            f"Found {len(dataframe)} data rows. "
            f"Columns: {actual_columns}. "
            f"Ensure the file has required columns: "
            f"emp_id, name, joining_date, mobile_number, designation."
        )

    return records

def import_employees(import_job):
    """
    Create employees from an uploaded people file (EmployeeImport job).

    * An emp_id that already exists is skipped (edit that person instead).
    * location: name or ID; shift_rule: code, ID or name. Unknown values are
      left blank and reported.
    * Each row has its own transaction, so one bad row never stops the file.
    The job is updated (counts, report, status) and its file deleted.
    Returns {"total_rows", "imported_rows", "skipped_rows", "details"}.
    """
    from django.db import transaction

    from app.models import Employee, EmployeeImport, Location, ShiftRule
    from app.storage import decrypted_copy

    with decrypted_copy(import_job.file) as plain_path:
        parsed_rows = parse_employee_file(plain_path)

    imported_rows = skipped_rows = 0
    details = []
    location_cache, shift_rule_cache = {}, {}

    def find_location(value):
        if value not in location_cache:
            obj = None
            if str(value).isdigit():
                obj = Location.objects.filter(id=int(value)).first()
            if obj is None:
                obj = Location.objects.filter(name__iexact=value).first()
            location_cache[value] = obj
        return location_cache[value]

    def find_shift(value):
        if value not in shift_rule_cache:
            obj = ShiftRule.objects.filter(code__iexact=value).first()
            if obj is None and str(value).isdigit():
                obj = ShiftRule.objects.filter(id=int(value)).first()
            if obj is None:
                obj = ShiftRule.objects.filter(name__iexact=value).first()
            shift_rule_cache[value] = obj
        return shift_rule_cache[value]

    for row_number, row in enumerate(parsed_rows, start=1):
        emp_id = row["emp_id"]
        if Employee.objects.filter(emp_id=emp_id).exists():
            skipped_rows += 1
            details.append(f"Record {row_number}: Employee ID '{emp_id}' already exists.")
            continue

        location_obj = find_location(row["location_id"]) if row.get("location_id") else None
        shift_rule_obj = find_shift(row["shift_rule_id"]) if row.get("shift_rule_id") else None
        if row.get("location_id") and location_obj is None:
            details.append(f"Record {row_number}: location '{row['location_id']}' not found - left blank.")
        if row.get("shift_rule_id") and shift_rule_obj is None:
            details.append(f"Record {row_number}: shift '{row['shift_rule_id']}' not found - left blank.")

        try:
            with transaction.atomic():
                Employee(
                    emp_id=emp_id,
                    name=row["name"],
                    joining_date=row["joining_date"],
                    mobile_number=row["mobile_number"] or "",
                    emergency_contact_number=row.get("emergency_contact_number") or "",
                    ctc_pm=row["ctc_pm"],
                    designation=row["designation"],
                    location=location_obj,
                    shift_rule=shift_rule_obj,
                    date_of_birth=row.get("date_of_birth"),
                    current_address=row.get("current_address", "") or "",
                    permanent_address=row.get("permanent_address", "") or "",
                    yearly_bonus=row["yearly_bonus"],
                    is_active=row["is_active"],
                ).save()
            imported_rows += 1
        except Exception as exc:  # noqa: BLE001 - report the row and continue
            skipped_rows += 1
            details.append(f"Record {row_number}: {exc}")

    import_job.total_rows = len(parsed_rows)
    import_job.imported_rows = imported_rows
    import_job.skipped_rows = skipped_rows
    import_job.error_message = "\n".join(details)
    import_job.status = EmployeeImport.Status.COMPLETED
    import_job.save()
    import_job.delete_file()
    return {
        "total_rows": len(parsed_rows),
        "imported_rows": imported_rows,
        "skipped_rows": skipped_rows,
        "details": details,
    }
