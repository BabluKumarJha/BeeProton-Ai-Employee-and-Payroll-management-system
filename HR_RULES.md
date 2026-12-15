# BeeProton PeopleDesk – Policy Settings Guide

**BeeProton PeopleDesk** · Designed and developed by **Bablu Kumar Jha** ·
GitHub: <https://github.com/bablukumarjha> · Website: <https://www.beeprotonai.info/>

Every organisation has its own working hours, grace time, late rule, fines and weekly offs.
PeopleDesk keeps **all of these as data** on the **Policy Settings** page, so nothing is hard-coded
and no code change is ever needed. The software ships with neutral defaults (section 2); each
organisation sets its own values once, and can always go back with **Restore default rules**.

---

## 1. First-time setup

```bash
pip install -r requirements.txt
python setup_env.py                 # creates .env with new random keys (secrets live ONLY in .env)
python manage.py migrate            # database + HR role groups
python manage.py createsuperuser
python manage.py collectstatic --noinput
python manage.py test app           # automated checks
```

Then sign in, open **Policy Settings** and work through the tabs from left to right.

## 2. Default rules (out of the box)

| Rule | Default | Where to change it |
|---|---|---|
| Main office working day | Location's start / end time (e.g. 09:00–17:00 = 8 h) | Policy Settings → Locations |
| Main office weekly off | Sunday | Main office tab |
| Branch / store daily working hours | **8 h** | Policy Settings → Branch & plant |
| Plant / site daily working hours | **9 h** | Policy Settings → Branch & plant |
| Daily grace (main office and branch / plant) | **10 min** | Main office / Branch & plant tabs |
| Late / early marks per half day (main office) | **3** marks = ½ day cut | Main office tab |
| Permissions per month | **0** (off) | Main office tab |
| Half-day split time | **blank = middle of the office day** | Main office tab |
| Worked less than | **4 h = Half Day** | Attendance tab |
| Missing punch (only IN or only OUT) | Half Day | Attendance tab |
| Plant: hours credited for a missing-punch half day | **4.5 h** (half of 9 h) | Branch & plant tab |
| Branch / plant: days worked per paid off | **6** days = 1 paid off, up to **4** a month | Branch & plant tab |
| Branch / plant: late / early fine | **0** (off) | Branch & plant tab |
| Middle shift (all branches) | 10:00–18:00 | Branch & plant tab |
| Bonus | 1 × monthly CTC after 12 months, paid in October | Payroll tab |

### Restore default rules

Policy Settings → bottom of the page → **Restore default rules** (asks for confirmation).

* Resets every **attendance, late, hours, offs, fine, payroll and bonus** rule to the table above.
* Keeps the **organisation name, tagline, address** and both **payslip email** settings.
* Needs the *change policy* permission (HR Manager / superuser), works only as a POST with a CSRF token,
  and is written to the **Audit Trail** with the list of fields that changed.
* After restoring, re-apply the rules to past days: `python manage.py recalculate_attendance`.

> Upgrading from an older version? The database still holds the old values.
> Run `python manage.py migrate`, then click **Restore default rules** (or type your own values).

## 3. Who can do what

| Role (Django group) | Access |
|---|---|
| Superuser | Everything, including Audit Trail and Data backup |
| **HR Manager** | People, payroll (generate, mark paid), Policy Settings, time off approval, imports |
| **HR Executive** | People (add / edit), attendance correction, imports, time off approval; views payroll |
| **HR Analyst** | Read-only + attendance / people imports |
| Employee | **My Desk** only – own attendance, time off, released payslips |

Add people to a group in **Django Admin → Users → (user) → Groups**.

## 4. How a day's attendance is decided

One rules engine (`app/services/hr_rules.py`) decides every employee-day, whether the punches came
from a file, a device, the API or a remote-work punch. In this order:

1. **Approved time off** and no punches → `Paid Leave` or `Loss of Pay` (unpaid).
2. **Holiday** (Holiday Calendar or device `H`) → `Holiday`; with punches → `Worked on Off`.
3. **Weekly off** – a device `WO` status is trusted (rotational offs); otherwise the main office weekly off day.
4. **Both punches** → worked less than *half-day hours* (default 4 h) = `Half Day`, otherwise `Present`.
5. **Missing punch** → `Half Day` (or Absent / Present – your choice).
6. No punches → `Absent`.
7. **Late mark** = IN after shift start + grace. **Early mark** = OUT before shift end − grace.
   Flexible shifts are never late.

HR can correct any day (pencil icon). Corrected days show *Edited* and are never overwritten by
re-imports or recalculation.

## 5. Staff groups – each has its own rules

Every location has a **type**: `Main office`, `Branch / store` or `Plant / site`.
A location with no type uses the general rules (section 4).

### Main office
* Office time = the location's start / end time (Policy Settings → Locations).
* Late coming and early going **count together**: every *N* marks = ½ day (default N = 3).
* Optional **permissions**: the first *P* late / early marks a month within the permission length are free (default P = 0).
* **Half-day sessions** (when *half day if late / early by more than* is set, default 120 min):
  * late / early up to that limit → Present + 1 mark;
  * more than that, but present at the split time → Half Day, no mark;
  * IN after or OUT before the split time → Absent + **HR to review** flag.
  * The split time is the middle of the office day unless you type one (09:00–17:00 → 13:00).
  * Set the limit to 0 to use only the *worked less than X hours* rule.
* Working on the weekly off or a holiday = one extra day's pay.

### Branch / store and Plant / site
* **Daily hours**: branch **8 h**, plant **9 h** (two separate settings).
* No fixed weekly off – **paid offs are earned**: 1 for every *D* days worked (default 6), up to 4 a month.
  The last off needs (days in month − offs) days worked.
* **Monthly hours** = worked hours + daily hours for every paid off / paid leave day.
  **Overtime** = monthly hours above *days employed × daily hours*.
  Example (30-day month, branch, 8 h): threshold 240 h; plant (9 h): 270 h.
  Hourly rate = CTC ÷ (days in month × daily hours).
* **Missing punch** = half day; plants also credit *missing-punch hours* (default 4.5 h).
* **Late / early fine**: Rs. per late or early day – **0 = off** (default).
* **Shifts**: Django Admin → Shift rules (start, end, grace, linked locations). The day's shift is the
  linked rule whose start is nearest the IN punch. Branch Opening / Middle / Closing rules are made from
  each branch's opening and closing time and its daily hours.
* **Plants that run round the clock**: IN today and OUT tomorrow = one working day (the IN day).
  *Longest shift* (16 h) and *break gap* (120 min) decide when a punch starts a new day.
* **Shift roster** (optional): Django Admin → Shift assignments overrides the shift for a date range.

## 6. Payroll formula

One function (`app/services/payroll.py → calculate_payroll`) feeds the profile, the payslip PDF,
My Desk and **Payroll Run**, so the numbers always agree.

```
per-day rate   = monthly CTC ÷ salary days (days in month, or a fixed number)
LOP days       = absent + ½ × half days + unpaid leave
               + ½ day for every N late / early marks (main office)
               + days before joining / after exit
               (+ sandwich days, + unmarked days – optional, off)
attendance cut = LOP days × per-day rate
extra pay      = weekly-off / holiday work × per-day rate + overtime (if on)
deductions     = PF + ESIC (within the wage limit) + PT + late fines + advance / loan instalment
net salary     = CTC − attendance cut + extra pay − deductions
final payable  = net salary + bonus
```

* **Bonus** = average monthly CTC of the 12 months before the payout month (a manual yearly bonus overrides it).
  Salary history is kept automatically when CTC changes.
* **Advances & loans**: deducted automatically each month, never more than the balance or the salary.
* **Payroll Run** stores the month for everyone; **Paid** locks a record.

## 7. Bringing in punches

Sidebar → **Devices & Punches**. Only open, documented formats are used – see
[docs/IMPORT_GUIDE.md](docs/IMPORT_GUIDE.md) and the sample files in `static/samples/`.

| Source | How |
|---|---|
| Punch-log sheet | CSV / XLSX / XLS with `emp_id, date, time, direction, device` |
| ZKTeco / eSSL ATTLOG | the `.dat` file the device writes to USB |
| Device push (ADMS) | device → Comm → Cloud server = this server; approve new devices |
| REST API | `POST /api/v1/punches/` with header `X-API-Key` (key in `.env`) |

* First punch = IN, last punch = OUT; repeated taps within 2 min are ignored.
* Night shifts: a morning OUT is attached to the previous day.
* The device user number must equal the PeopleDesk employee ID (leading zeros ignored).
  Unknown codes are kept and linked once the person is added (**Rebuild attendance**).
* API keys and device passwords live only in `.env`, never in the database.

## 8. Holiday Calendar

Sidebar → **Holiday Calendar**: list, add, or import CSV / XLSX with `Date, Holiday Name, Location, Paid`
(sample: `static/samples/holiday_list_sample.csv`). Blank location = every location.
Re-importing updates, never duplicates. *Update attendance* re-applies the rules for those dates.

## 9. Leaving and re-hiring

Profile → **Disable**: last working day, reason, **Can we rehire?** and remarks – all compulsory, all kept
in the status history. *Do NOT rehire* people are flagged on the profile and on **Add person**
(matched by mobile number). Re-hire sets a new joining date and keeps the old service in history.

## 10. Two sign-ins

* **HR sign-in** (`/login/`) – the HR panel, as per role.
* **My Desk sign-in** (`/employee/login/`) – everyone, HR staff included, sees only their own data.
  HR pages and Django Admin are blocked in that session, even for a superuser.

## 11. Remote Work (main office staff only)

* HR-added requests are approved at once; employee requests wait for Approve / Reject.
* On an approved day the employee presses **Punch In / Punch Out** on My Desk; signing in is not attendance.
* Policy Settings → *Remote work attendance*: **punch in / out** (default – judged like office punches) or
  **approval only** (approved day = Present).
* One request ≤ 31 days; employees can ask up to 90 days ahead; HR can record up to 60 days back.

## 12. Audit Trail and backups (superuser only)

* **Audit Trail**: every add / change / delete with who, when, IP and old → new values.
  Passwords show as "(changed)", encrypted fields as "(hidden)". Read-only.
* **Data backup**: encrypted database copy (keys from `.env`), Excel or JSON export.
  Daily backup for free with Windows Task Scheduler or cron:
  `python manage.py backup_database --keep 30`.
* Restore: `python manage.py decrypt_backup backups/<file>.sqlite3.enc --out restored.sqlite3`.
* Keep a safe copy of `.env` – without it backups cannot be opened. Never upload `.env`, `db.sqlite3`
  or `backups/` to GitHub.
