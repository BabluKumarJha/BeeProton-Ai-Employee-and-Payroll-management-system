# Import guide – BeeProton PeopleDesk

Three things can be uploaded in bulk: **people**, **attendance punches** and **holidays**.
Every upload page has a *Sample files* box – download the sample, replace the example rows,
upload. The same samples are in [`static/samples/`](../static/samples/).

All imports use **open, publicly documented formats**. No vendor's private report layout is needed.

---

## 1. People (employees)

**Where:** People → *Import* · **File:** `.xlsx` or `.xls` (first sheet) ·
**Sample:** [`employee_import_sample.xlsx`](../static/samples/employee_import_sample.xlsx)

| Column | Required | Example | Notes |
|---|---|---|---|
| `emp_id` | yes | `1001` | Must be the same number the biometric device uses as user ID / PIN |
| `name` | yes | `Aarav Sharma` | |
| `joining_date` | yes | `01-04-2025` | DD-MM-YYYY or an Excel date cell |
| `designation` | yes | `Accountant` | |
| `mobile_number` | – | `9820011111` | Stored encrypted |
| `ctc_pm` | – | `32000` | Monthly CTC |
| `location` | – | `Main Office` | Location name or ID (create locations first) |
| `shift_rule` | – | `GS` | Shift code or ID |
| `date_of_birth` | – | `12-08-1994` | Stored encrypted |
| `emergency_contact_number`, `current_address`, `permanent_address` | – | | Stored encrypted |
| `yearly_bonus` | – | `0` | |
| `is_active` | – | `Yes` | Yes / No |

An `emp_id` that already exists is skipped – edit that person in the app instead.

---

## 2. Attendance punches

**Where:** Attendance Calendar → *Import punches*.
Punches are stored as raw punches; the **policy settings** then decide each day
(present, half day, late mark, overtime …) exactly as for punches pushed live by a device.
Uploading the same file twice is safe – punches already stored are skipped.
Days corrected by hand are never overwritten.

### 2a. Punch-log sheet – `.csv`, `.xlsx`, `.xls`

One row per punch. **Samples:** [`attendance_punch_log_sample.csv`](../static/samples/attendance_punch_log_sample.csv) ·
[`attendance_punch_log_sample.xlsx`](../static/samples/attendance_punch_log_sample.xlsx)

```csv
emp_id,date,time,direction,device
1001,2026-12-01,09:52,IN,HQ-GATE-1
1001,2026-12-01,18:07,OUT,HQ-GATE-1
```

| Column | Required | Also accepted as header | Values |
|---|---|---|---|
| `emp_id` | yes | employee id, employee code, user id, pin, enroll no, ac-no, badge | device user ID |
| `date` + `time` | yes* | punch date / log date · clock time | `2026-12-01`, `01-12-2026`, `01/12/2026`, `01 Dec 2026` · `09:52`, `09:52:30`, `9:52 AM` |
| `datetime` | yes* | punch time, timestamp, check time, log time | `2026-12-01 09:52:00` |
| `direction` | – | in/out, type, state, check type, punch type | `IN` / `OUT`, `I` / `O`, `Check-In` / `C/Out`, `0` / `1` |
| `device` | – | serial, sn, terminal, device name | device serial or name |

\* either `date` + `time`, or one `datetime` column. A title row above the header is fine;
comma, semicolon, tab and `|` separated CSV files are detected automatically.
Without `direction`, the first punch of the day is IN and the last is OUT.

### 2b. ZKTeco / eSSL ATTLOG – `.dat`

The raw attendance log written by ZKTeco-protocol devices (ZKTeco, eSSL and rebrands) when you
download attendance to a USB stick (`<n>_attlog.dat`). It is the same record the devices send
over the ADMS push protocol. **Sample:** [`attendance_attlog_sample.dat`](../static/samples/attendance_attlog_sample.dat)

```text
     1001	2026-12-01 09:52:00	0	1	0	0
     1001	2026-12-01 18:07:00	1	1	0	0
```

`PIN <TAB> date time <TAB> state <TAB> verify <TAB> work code <TAB> reserved`

| State | Meaning | Used as |
|---|---|---|
| 0 | Check-in | IN |
| 1 | Check-out | OUT |
| 2 | Break-out | OUT |
| 3 | Break-in | IN |
| 4 | Overtime-in | IN |
| 5 | Overtime-out | OUT |

Codes not yet in PeopleDesk are kept and linked automatically once that person is added.

### 2c. Live punches (no file)

* **ADMS push** – set the device's *Cloud Server / ADMS* address to your PeopleDesk server
  (`/iclock/cdata`). Approve the device by serial number on *Devices & Punches*.
* **REST API** – `POST /api/v1/punches/` with an `X-API-Key` header (key in `.env`).

---

## 3. Holidays

**Where:** Holiday Calendar → *Import* · **File:** `.csv`, `.xlsx` or `.xls` ·
**Sample:** [`holiday_list_sample.csv`](../static/samples/holiday_list_sample.csv)

```csv
Date,Holiday Name,Location,Paid
26-01-2026,Republic Day,All,Yes
08-11-2026,Diwali,"Main Office, City Centre Store",Yes
```

| Column | Required | Notes |
|---|---|---|
| `Date` | yes | DD-MM-YYYY, DD/MM/YYYY, YYYY-MM-DD, `26 Jan 2026` or an Excel date |
| `Holiday Name` | yes | also: Name, Holiday, Occasion, Festival |
| `Location` | – | blank or `All` = every location; several names separated by commas |
| `Paid` | – | blank = Yes; Yes / No, Paid / Unpaid, 1 / 0 |

---

## Upload limits

Uploads are rate-limited (default 12 uploads per 10 minutes per user, `RATE_LIMIT_UPLOAD` in `.env`)
and files must be smaller than `MAX_UPLOAD_MB` (default 10 MB). When a limit is reached you are
sent back to the page with a pop-up saying how long to wait.
