<p align="center">
  <img src="static/app/img/logo.png" alt="BeeProton PeopleDesk logo" width="150">
</p>

<h1 align="center">BeeProton PeopleDesk</h1>

<p align="center"><b>People, Attendance &amp; Payroll</b></p>

<p align="center">
  A secure, self-hosted HR suite for small and mid-sized organisations:<br>
  people · attendance calendar · open punch formats · time off · remote work · payroll · payslips · hiring
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white">
  <img alt="Django" src="https://img.shields.io/badge/Django-6.1-092E20?logo=django&logoColor=white">
  <img alt="Database" src="https://img.shields.io/badge/DB-SQLite%20%7C%20PostgreSQL-336791?logo=postgresql&logoColor=white">
  <img alt="Bootstrap" src="https://img.shields.io/badge/UI-Bootstrap%205-7952B3?logo=bootstrap&logoColor=white">
  <img alt="Encryption" src="https://img.shields.io/badge/Data-encrypted%20at%20rest-2E7D32">
  <img alt="Cost" src="https://img.shields.io/badge/Stack-100%25%20free%20%26%20open%20source-1F4E79">
</p>

<p align="center">
  <b>Designed and developed by Bablu Kumar Jha</b><br>
  <a href="https://github.com/bablukumarjha">GitHub</a> ·
  <a href="https://www.beeprotonai.info/">Website</a>
</p>

---

## Table of contents

1. [About the project](#1-about-the-project)
2. [Key features](#2-key-features)
3. [Tech stack](#3-tech-stack)
4. [Architecture](#4-architecture)
5. [Why this architecture for this problem](#5-why-this-architecture-for-this-problem)
6. [Security design](#6-security-design)
7. [Database, indexing and scaling](#7-database-indexing-and-scaling)
8. [Project structure](#8-project-structure)
9. [Getting started](#9-getting-started)
10. [Management commands](#10-management-commands)
11. [Testing](#11-testing)
12. [Roadmap](#12-roadmap)
13. [Credits and licences](#13-credits-and-licences)

---

## 1. About the project

**BeeProton PeopleDesk** is a complete Human Resource Management System (HRMS) built with
Python and Django. It covers the whole monthly HR cycle – from the employee's first
day, through daily attendance and leave, to payroll, payslips and exit.

It is a **generic product**:

* **No organisation data is built in.** There are no company names, locations, shift
  timings, salary structures or HR policies hard-coded in the software.
* **Every rule is configuration.** Working hours, grace periods, weekly offs, late-mark
  rules, half-day rules, overtime, bonus, statutory deductions, holidays and leave are set
  by each organisation on the **Policy Settings** page (stored in the database) and in a `.env` file.
* **Neutral defaults, one-click restore.** Out of the box: an 8-hour office / branch day, a 9-hour
  plant day, 10 minutes' grace, 3 late marks = ½ day, no fines. Each organisation types its own
  values, and **Restore default rules** takes it back to the defaults at any time.
* **Brand it as your own.** Organisation name, logo and brand colour are settings.

The same codebase can therefore run an office of 10 people or a multi-location business
with head office, branch/store and plant/warehouse staff – each location type with its own
rule set.

> This repository is a portfolio project. It demonstrates end-to-end product design:
> domain modelling, a rules engine, payroll logic, security hardening, encryption at rest,
> hardware (biometric) integration, testing and deployment.

### Screenshots

<p align="center">
  <img src="docs/screenshots/sign_in.png" alt="Sign-in screen" width="900">
</p>

| Overview | Attendance Calendar |
|---|---|
| ![Overview](docs/screenshots/overview.png) | ![Attendance calendar](docs/screenshots/attendance_calendar.png) |

| Day details pop-up | Import punches (toast message) |
|---|---|
| ![Day pop-up](docs/screenshots/attendance_day_popup.png) | ![Import punches](docs/screenshots/import_punches.png) |

| Confirmation pop-up | People directory |
|---|---|
| ![Confirm pop-up](docs/screenshots/confirm_popup.png) | ![People](docs/screenshots/people.png) |

| Person profile | Policy Settings (restore defaults + toast) |
|---|---|
| ![Person profile](docs/screenshots/person_profile.png) | ![Policy Settings](docs/screenshots/policy_settings.png) |

| Rate limit (429) | Mobile sign-in |
|---|---|
| ![Too many requests](docs/screenshots/rate_limited.png) | <img src="docs/screenshots/sign_in_mobile.png" alt="Mobile sign-in" width="260"> |

*Screenshots use invented demo data.*

---

## 2. Key features

### People
* People directory with profile, designation, location, shift and salary details
* Bulk **Excel import** of people with validation and an error report ([sample file](static/samples/employee_import_sample.xlsx))
* Staff types – **payroll staff** and **contract staff** – with different payslip formats
* Salary revisions, shift assignments, status history (active, resigned, absconded, terminated …),
  exit reasons, full & final and rehire eligibility
* **People Finder** – advanced filters and Excel export
* **Person profile** – a header card with quick actions, a side column (work, contact, pay history)
  and tabs for the month summary, day-by-day attendance, a live payslip preview and the full history

### Attendance
* **Attendance Calendar** – people × days grid with colour-coded status cells, monthly totals,
  late / missing-punch markers and a pop-up with the day's punches; a *Day list* view for filtering
* **Open import formats only** – a punch-log sheet (CSV / Excel: `emp_id, date, time, direction`)
  or the **ZKTeco / eSSL ATTLOG** `.dat` file devices save to USB ([import guide](docs/IMPORT_GUIDE.md))
* **Live punches** – ZKTeco-protocol devices push over the open ADMS protocol, or any system posts
  to the REST API; devices are approved by serial number
* A single **attendance rules engine** decides each day: Present, Half day, Absent, Weekly off,
  Holiday, Leave, Work-from-home, missing punch – with late / early marks
* Night shifts that cross midnight are paired correctly into one working day
* Manual correction by HR, with every change recorded in the audit log
* "Apply rules to existing attendance" – recalculates history when a rule changes

### Policy Settings – every organisation sets its own rules
Working hours, grace time, late rules, offs and fines differ from company to company, so none of
them are fixed in code. They are fields on the **Policy Settings** page, grouped in tabs:

| Rule | Default | Applies to |
|---|---|---|
| Daily working hours | **8 h** | main office (from its start / end time) and branches |
| Daily working hours | **9 h** | plants / sites |
| Daily grace | 10 min | everyone |
| Late / early marks per ½-day cut | 3 | main office |
| Permissions per month | 0 (off) | main office |
| Half-day split | middle of the office day | main office |
| Worked less than | 4 h = Half Day | everyone |
| Paid offs | 1 per 6 days worked, max 4 a month | branches and plants |
| Late / early fine | Rs. 0 (off) | branches and plants |

* **Restore default rules** – one button (with a confirmation pop-up) puts every attendance, hours,
  late, fine, payroll and bonus rule back to the defaults; the organisation name and payslip e-mail
  settings are kept. Only users with the *change policy* permission can use it, it accepts only a
  POST with a CSRF token, it is rate-limited and every reset is written to the audit log.
* Overtime for branches and plants is measured against *days × daily hours*
  (30-day month: 240 h for an 8 h branch, 270 h for a 9 h plant).
* Full rule reference: [HR_RULES.md](HR_RULES.md).

### Time off, holidays and remote work
* **Time off** requests with approval workflow, paid / unpaid (LOP) leave
* **Holiday Calendar** per location, bulk import from CSV / Excel ([sample file](static/samples/holiday_list_sample.csv))
* **Remote work** with punch-in / punch-out from *My Desk*, approval workflow,
  and configurable rules for how a remote day counts in attendance

### Payroll
* **One payroll formula** used everywhere – Payroll Run page, payslip PDF, My Desk and
  Excel export always show the same numbers
* Loss-of-pay calculation from attendance, extra pay for working on offs/holidays, overtime
* Statutory deductions (PF, ESIC, Professional Tax) – all rates and modes configurable
* Advances and loans with instalment recovery (never below zero)
* Annual / anniversary / monthly **bonus** with a **Bonus Planner**
* **Payslip PDFs** (ReportLab) and bulk **e-mailing of payslips**

### Hiring
* Open positions, candidate pipeline with stages, recruitment agencies and source tracking

### My Desk (employee self-service)
* Separate login for employees: own attendance, time off, remote work and payslips only
* Employees can never open the HR panel or the admin console

### Design
* Own **"Violet Hive"** theme – violet for actions, amber for highlights, plum for dark surfaces
* **Pop-ups instead of browser dialogs** – styled confirmation dialogs for every risky action and
  toast messages (auto-hide, pause on hover, errors stay until closed)
* Serif display headings (Instrument Serif), clean UI text (Geist) and tabular numbers (Geist Mono) for salary figures
* The whole theme lives in one file, `static/app/css/tokens.css`
* Responsive: the sidebar slides in on phones and tablets

### Administration
* Role-based access: **HR Manager**, **HR Executive**, **HR Analyst** (read-only) and **Employee**
* Full **audit log** – who changed what, when and from which IP
* Encrypted **database backups** with one click or on a schedule, and restore tooling

---

## 3. Tech stack

| Layer | Technology | Why |
|---|---|---|
| Language | Python 3.13 | Same language for web, data processing and reports |
| Web framework | Django 6.1 | ORM, migrations, auth, admin, CSRF/CSP protection out of the box |
| Data processing | pandas, NumPy, openpyxl, xlrd | Reliable Excel / CSV import of attendance and employees |
| PDF | ReportLab | Pixel-precise payslips without a browser engine |
| Security | cryptography (Fernet), argon2-cffi | Encryption at rest, strongest password hashing |
| Static files | WhiteNoise | Compressed, cache-busted static files without a separate web server |
| UI | Bootstrap 5 + own "Violet Hive" theme, Bootstrap Icons, Geist, Geist Mono, Instrument Serif | Self-hosted – no CDN, works on an office LAN without internet |
| Database | SQLite (WAL) → PostgreSQL | Zero setup for small teams, one setting to scale up |
| Cache (optional) | Redis / database cache | Shared login-lockout counters across several workers |
| App server | waitress (Windows) / gunicorn (Linux) | Production serving behind nginx / IIS |

Everything in the stack is **free and open source** – there is no paid service, API or licence.

---

## 4. Architecture

BeeProton PeopleDesk is a **modular monolith**: one Django project, one deployable unit,
with clear internal layers.

```mermaid
flowchart TB
    subgraph Clients
        HR[HR users<br/>HR panel]
        EMP[Employees<br/>self-service portal]
        ADM[Superuser<br/>admin console at secret URL]
        DEV[Biometric devices<br/>push / pull]
    end

    subgraph Django["Django application (modular monolith)"]
        MW[Security middleware<br/>CSP · idle timeout · portal guard · lockout · rate limits]
        V[Views + Forms<br/>thin request handling]
        P[Permission layer<br/>roles and groups]
        subgraph Services["Service layer (business logic)"]
            RULES[Attendance rules engine]
            PAY[Payroll engine]
            IMP[Open-format importers<br/>punch log · ATTLOG · people · holidays]
            BIO[Biometric providers]
            MAIL[Payslip mailer]
            BAK[Encrypted backups]
        end
        M[Models + encrypted fields<br/>Django ORM]
        AUD[Audit log]
    end

    CFG[(.env<br/>secrets and keys)]
    POL[(HRPolicy · ShiftRule<br/>rules as data)]
    DB[(SQLite WAL / PostgreSQL<br/>encrypted personal columns)]
    FS[(Private uploads and backups<br/>encrypted on disk)]

    HR --> MW
    EMP --> MW
    ADM --> MW
    DEV --> MW
    MW --> V --> P --> Services
    Services --> M --> DB
    RULES --> POL
    PAY --> POL
    IMP --> FS
    BAK --> FS
    M --> AUD
    CFG -.keys.-> M
    CFG -.passwords.-> MAIL
```

### Request flow

1. A request passes the **security middleware** (security headers, session idle timeout,
   employee-portal guard, login lockout, **rate limiting**).
2. **Views** stay thin – they validate input with Django forms and check permissions.
3. All business decisions happen in the **service layer** (`app/services/`):
   the attendance rules engine, the payroll engine, importers, biometric clients, mailer and backups.
4. **Models** store data through the ORM; personal fields are encrypted transparently by custom
   model fields before they reach the database.
5. Every create / update / delete is written to the **audit log**.

### The two engines

* **Attendance rules engine** (`app/services/hr_rules.py`) – the *only* place that decides what a
  day means. It is used by the biometric import, the manual correction screen, the
  "apply rules" button and the `recalculate_attendance` command, so a day can never be judged
  two different ways. Days are evaluated in a fixed priority order: leave → holiday → weekly off →
  work from home → device status → punches → missing-punch policy → absent.
* **Payroll engine** (`app/services/payroll.py`) – `calculate_payroll(employee, year, month)` is the
  *only* salary formula in the project. The payroll page, the PDF slip, the employee portal and the
  Excel export all call it, so the numbers always match.

Both engines read their thresholds from **`HRPolicy`** (organisation-wide) and **`ShiftRule`**
(per shift) records – changing a rule never needs a code change or a redeploy.
`HRPolicy.reset_rules_to_defaults()` restores every rule field to its model default while keeping
the organisation and e-mail fields, so "the defaults" are defined in exactly one place – the model.

---

## 5. Why this architecture for this problem

An architecture is only "good" relative to the problem it solves. This section starts from
the problem, lists the constraints it creates, and then shows how each design decision answers
one of them – including the alternatives that were considered and rejected.

### 5.1 The problem

Most small and mid-sized organisations (roughly 10 – 500 employees, often spread over several
locations) run HR like this:

1. A biometric device records punches. Once a month someone exports them to Excel.
2. HR goes through the sheet by hand: who was late, who took a half day, who worked on a holiday,
   whose leave was approved.
3. A second spreadsheet turns those days into salary, deductions, advances and bonus.
4. Payslips are typed or mail-merged and sent one by one.
5. Employees call HR to ask "how many days was I marked absent?" or "please resend my slip".

This creates six concrete problems:

| # | Problem | What goes wrong today |
|---|---|---|
| P1 | **Rules are applied by people, not by a system** | Two HR staff judge the same late punch differently; salary disputes follow |
| P2 | **Every organisation – and every location – has different rules, and they change** | Shift times, grace minutes, weekly offs, overtime and bonus differ between head office, branches and plants, and are revised every few months |
| P3 | **Salary and personal data are highly sensitive** | Sheets with salaries, phone numbers and addresses are e-mailed around and copied to USB drives |
| P4 | **Attendance comes from different devices and formats** | Each biometric vendor has its own export layout and API |
| P5 | **No IT team, almost no budget, unreliable internet** | The software must run on one office PC or a small server, be maintained by one person, and keep working on the office LAN |
| P6 | **HR is the bottleneck for every employee question** | Simple look-ups (attendance, leave balance, slips) take HR's time every day |

There is also one fact about the *workload* that shapes everything: **HR is a monthly batch
process with a small number of users.** A handful of HR users, a few hundred employees, one big
calculation at month end – not millions of concurrent requests.

### 5.2 From problem to architecture

| Problem | Architectural decision |
|---|---|
| P1 – rules applied inconsistently | **One rules engine** decides every attendance day, **one payroll function** calculates every salary; all screens, PDFs and exports call them |
| P2 – rules differ and change | **Rules stored as data** (`HRPolicy`, `ShiftRule`, location types) and edited on a page – no code change, no redeploy |
| P3 – sensitive data | **Encryption at rest**, **secrets only in `.env`**, role-based access, audit log, strict browser security |
| P4 – many device formats | **Open formats only** – punch-log sheet, ZKTeco / eSSL ATTLOG, ADMS push, REST API – all turned into raw punches for the same rules engine |
| P5 – no IT team, no budget, weak internet | **Modular monolith** in Django, **SQLite by default**, **server-rendered pages** with **self-hosted assets**, **scheduled commands** instead of extra servers, **100 % free stack** |
| P6 – HR bottleneck | **Employee self-service portal** on the same data, isolated from the HR panel |

### 5.3 Each decision in detail

**1. A modular monolith (P5, P1).**
HR data is tightly connected: leave changes attendance, attendance changes salary, salary changes
the slip and the bonus. In microservices every one of those links becomes a network call and a
consistency problem, and a one-person team would have to deploy and monitor several services.
A single Django project keeps **one database transaction, one deployment and one place to debug**.
Inside it, the business logic is still split into independent modules in `app/services/`
(rules, payroll, importers, biometric, mail, backup), so any of them could be extracted later
if the scale ever demanded it.

**2. A service layer with a single source of truth (P1).**
The real cause of salary disputes is that the same rule gets applied in several places.
So there is exactly **one** function that decides what a day means (`hr_rules.py`) and exactly
**one** function that calculates salary (`payroll.py`). The payroll page, the payslip PDF,
the Excel export, the e-mailed slip and the employee portal all call the same function – they
*cannot* disagree. Views stay thin; they only validate input and check permissions.

**3. Rules as data, not code (P2).**
If thresholds were written in Python, every policy change would need a developer and a
redeploy, and the product could only ever fit one employer. Instead, every threshold – shift
start/end, grace minutes, half-day limits, late-mark rules, weekly-off patterns, overtime,
bonus, statutory-deduction modes – is a database field edited on the **Policy Settings** page.
**Location types** (head office, branch/store, plant/warehouse) let one installation apply
different rule sets to different groups of staff. A "recalculate" command re-applies the
current rules to past months, so a corrected rule fixes history too.
The shipped defaults are deliberately **neutral** (8 h office / branch, 9 h plant, 10 min grace,
no fines); they belong to no real employer, and a **Restore default rules** button lets any
organisation start again from them.

**4. Security built into the data layer, not added on top (P3).**
A leaked database file or backup should be useless. Personal fields are encrypted with
**Fernet (AES + HMAC)** inside custom model fields, so no view can forget to encrypt.
Encrypted columns cannot be searched with `LIKE`, so a **keyed HMAC blind index** allows exact
mobile-number search without storing the number in clear. Uploaded files and backups are
encrypted on disk. All keys and passwords live only in `.env`, and the app refuses to start
without them. Every change is written to an **audit log** that hides encrypted values.

**5. Open punch formats in, raw punches inside (P4).**
A vendor's private report layout ties the software to that vendor and breaks when the vendor
changes it. PeopleDesk therefore reads only **open, publicly documented formats**: a simple
punch-log sheet (one row per punch – any device software can export it) and the **ZKTeco / eSSL
ATTLOG** record that ZKTeco-protocol devices write to USB and send over ADMS. Both are turned into
*raw punches*, never into finished days, so the policy settings – not the device software –
decide what a day means. Duplicate punches are ignored, so re-uploading a file is always safe.

**5b. Pluggable live providers – the strategy pattern (P4).**
Every vendor exposes punches differently. Each vendor is one small class with one method,
`fetch(date_from, date_to)`, returning a common punch format. Devices can also **push** punches
to a protected endpoint, accepted only from approved serial numbers. Whatever the source
(API pull, ADMS device push, punch-log sheet, ATTLOG file, manual entry), punches end up in the same rules engine –
so adding a vendor never touches attendance or payroll logic.

**6. Server-rendered pages with self-hosted assets (P5, P3).**
Most HR screens are forms and tables. Server rendering needs **no build step and no Node
toolchain**, so the person maintaining it needs only Python. Because templates contain no inline
code and every asset (CSS, JS, fonts, icons) is served by the app itself, a **strict
Content-Security-Policy** can block third-party scripts entirely – and the app keeps working on
an office LAN with no internet connection.

**7. Strict separation of HTML, CSS and JavaScript (P5, P3).**
Each page has one template (markup only), one CSS file and one JS file with the same name.
Behaviour is declared with `data-*` attributes and wired up by `core.js`. This keeps a growing
app easy to navigate for a single maintainer, lets the whole theme change from `tokens.css`,
and is what makes the strict CSP possible. The same split applies on the server: views only
parse the request and check permissions, while calendars, imports, rules and payroll live in
`app/services/`. Automated tests enforce all of it – no `<style>`, `style=""`, inline `<script>` or
`on…=` handlers in templates, no template tags inside JS/CSS, every page script in strict mode,
every linked static file present, and no oversized view functions.

**8. SQLite first, PostgreSQL when needed (P5 + the batch workload).**
The workload is a few HR users and a monthly batch, which SQLite in **WAL mode** (with immediate
transactions and a busy timeout) handles comfortably, with zero installation and a single file
to back up. Larger installations switch to PostgreSQL by changing `DATABASE_URL` – the ORM means
no code change. Indexes are defined on every filter the screens actually use.

**9. Scheduled management commands instead of a task queue (P5 + the batch workload).**
Backups, payroll generation, slip e-mails, biometric sync and attendance recalculation are
monthly or daily jobs, not real-time events. Running them as Django management commands from
**Windows Task Scheduler or cron** avoids Celery, Redis and a message broker – three more things
to install, secure and keep running.

**10. A separate employee portal on the same data (P6).**
Employees sign in to their own portal and see only their attendance, leave, WFH and salary
slips. Middleware keeps portal sessions out of the HR panel and the admin console, so
self-service never widens access to anyone else's data.

**11. Rate limiting in one middleware (P3, P5).**
A small office server must survive a stuck biometric device, a script hammering the API or a
user double-clicking "Generate payroll". `app/ratelimit.py` applies fixed-window limits per user
(or per IP for sign-in, devices and the API) using Django's cache – no extra package or server.
Limits differ by risk: sign-in posts, file uploads, payroll / processing runs, exports, remote-work
punches, device pushes, API calls and a global per-user ceiling, all tunable in `.env`.
A blocked browser user is sent back to the page with a **pop-up** telling them how long to wait
(or sees a 429 page with a countdown); API clients get JSON and devices plain text, always with a
`Retry-After` header and a security-log entry.

**12. Pop-ups that work under a strict CSP (P3).**
Browser `confirm()` boxes cannot be styled and look like phishing prompts. Every `data-confirm`
action now opens a styled dialog (red for delete / disable / reject), and messages appear as toasts.
Both are built by `core.js` from data attributes – no inline script – so the strict
Content-Security-Policy stays intact.

**13. A 100 % free and open-source stack (P5).**
Python, Django, SQLite/PostgreSQL, ReportLab, pandas, Bootstrap and self-hosted open-licence
fonts – no licence fees, no paid APIs, no per-user SaaS pricing.

### 5.4 Alternatives considered and rejected

| Alternative | Why it was rejected for this problem |
|---|---|
| **Microservices** | Tightly linked HR data would need distributed transactions; too much operations work for a one-person team |
| **React / Angular SPA + REST API** | Adds a Node build chain and a second codebase; harder to run a strict CSP; no real benefit for form-and-table screens |
| **Celery + Redis for jobs** | The work is a scheduled monthly/daily batch; a queue adds servers to maintain with no gain |
| **NoSQL database** | Payroll is relational (employee → attendance → payroll → slip) and needs transactions and joins |
| **Hosted SaaS HRMS** | Recurring per-user fees, salary data on a third-party server, and rules that cannot be bent to each organisation |
| **Excel macros / VBA** | Exactly the current problem: rules hidden in cells, no access control, no audit trail, no encryption |

### 5.5 Trade-offs accepted

| Choice | Cost accepted | Why it is acceptable here |
|---|---|---|
| Server-rendered UI | Less "app-like" interactivity | HR work is forms and tables |
| Encrypted columns | No partial (`LIKE`) search on encrypted fields | Exact search through the blind index covers the real need |
| Monolith | All modules deploy together | One small team, one deployment |
| SQLite default | One writer at a time | Few HR users; switch to PostgreSQL with one setting |
| No task queue | Jobs run on a schedule, not instantly | Monthly HR work does not need real-time processing |

---

## 6. Security design

| Area | What is in place |
|---|---|
| Secrets | Only in `.env`; the app refuses to start without them |
| Encryption at rest | Personal fields of employees and candidates, uploaded import files and database backups (Fernet: AES + HMAC) |
| Search on encrypted data | Keyed HMAC blind index – full mobile number in any format |
| Key rotation | New key first in `FIELD_ENCRYPTION_KEYS`, then `rotate_encryption_keys` |
| Passwords | Argon2 hashing, minimum length, common / numeric passwords refused |
| Brute force | Login lockout per username and per IP, for HR, employee and admin logins |
| Rate limiting | Per-user / per-IP limits for sign-in, uploads, payroll runs, exports, device pushes, API and all pages; pop-up or 429 with `Retry-After` |
| Sessions | Expire at browser close, after a maximum age and after idle time; HttpOnly, SameSite, `__Secure-` cookies on HTTPS |
| Browser protection | Strict Content-Security-Policy, no framing, nosniff, strict referrer, Permissions-Policy, COOP/CORP, `no-store` on pages with personal or salary data, HSTS + HTTPS redirect |
| Access control | Role-based groups; employees see only their own data; salary pages limited to HR roles |
| Admin | Django admin at a secret path, unreachable from employee-portal sessions; backup pages superuser-only |
| Audit log | Who changed what, when, from which IP; encrypted values shown as "(hidden)", passwords as "(changed)"; `X-Forwarded-For` trusted only behind a configured proxy |
| Uploads | Size limit, extension and content checks, private folder never served over HTTP, owner-only file permissions |
| Policy changes | Permission-checked, POST + CSRF only, rate-limited, confirmation pop-up, every change and reset in the audit log |
| Front-end code | No inline script or style (enforced by tests), all user text escaped before it reaches `innerHTML`, `noopener` on new tabs |
| Logging | Rotating log file for errors and security events; personal data is never logged |

Production check: `python manage.py check --deploy` with `DJANGO_HTTPS=1`.

---

## 7. Database, indexing and scaling

* **Indexes on every common filter** – employee (location + active, employment type + active,
  designation, exit date, name, joining date, mobile hash), attendance (date + status, review flag,
  employee + source), payroll (year + month + status), leave and WFH (employee + status + dates),
  advances, status log, shift roster, audit log (record + time, user + time) and candidates
  (status + date, agency + date).
* **Several workers** – set `CACHE_URL` to Redis or the database cache so lockout counters and
  cached settings are shared, then run `waitress` (Windows) or `gunicorn -w 4` (Linux) behind
  nginx / IIS with HTTPS.
* **Static files** served by WhiteNoise with compression and long-lived cache-busting names.

---

## 8. Project structure

```
PeopleDesk/
├── manage.py
├── setup_env.py               # creates .env with new random secret keys
├── .env.example               # every setting, documented (no real secrets)
├── requirements.txt
├── HR_RULES.md                # how the policy settings work
├── docs/
│   ├── IMPORT_GUIDE.md        # people, punch and holiday file formats
│   └── screenshots/
├── beeproton/                 # Django project: settings, urls, wsgi/asgi, .env loader
├── app/
│   ├── models.py              # domain model (employees, attendance, payroll, policy …)
│   ├── views*.py  forms*.py   # thin request handling, one views file per module
│   ├── services/              # business logic
│   │   ├── hr_rules.py        #   attendance rules engine
│   │   ├── payroll.py         #   payroll engine (single salary formula)
│   │   ├── attendance_importer.py  employee_importer.py  holiday_importer.py
│   │   ├── attendance_calendar.py  #   month grid for the Attendance Calendar
│   │   ├── biometric/         #   vendor providers, device push endpoint, punch pairing
│   │   ├── salary_mail.py     #   payslip e-mails
│   │   ├── bonus_forecast.py
│   │   └── backup.py          #   encrypted backups
│   ├── crypto.py  fields.py  storage.py   # encryption at rest
│   ├── security.py  login_guard.py  ratelimit.py  middleware.py  permission.py  roles.py
│   ├── audit.py               # audit log
│   ├── salary_slip_pdf.py     # ReportLab payslip
│   ├── branding.py            # product name, version and credit in one place
│   ├── management/commands/   # backup, payroll, sync, key rotation …
│   ├── templates/             # markup only – one template per page + partials
│   └── tests/                 # automated tests, separate from app code
└── static/
    ├── app/css/               # tokens.css (theme colours & fonts) · base · layout · auth · components/ · pages/
    ├── app/js/                # core.js + pages/ (one file per page)
    ├── app/img/               # BP shield logo, bee favicon, developer photo
    ├── samples/               # downloadable sample files for every import
    └── vendor/                # Bootstrap, icons, Geist + Instrument Serif fonts – self-hosted, no CDN
```

---

## 9. Getting started

**Requirements:** Python 3.13, Git. Works on Windows and Linux.

```bash
git clone https://github.com/bablukumarjha/<repository-name>.git
cd <repository-name>

python -m venv .venv
.venv\Scripts\activate            # Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt

python setup_env.py               # creates .env with new random secret keys
# edit .env: ORG_NAME, DJANGO_ALLOWED_HOSTS, e-mail settings …

python manage.py migrate          # creates the database and HR role groups
python manage.py createsuperuser
python manage.py collectstatic
python manage.py runserver
```

Open <http://127.0.0.1:8000>, sign in, then go to **Policy Settings** to set your organisation name,
locations, timings and payroll rules. Until you change them, the neutral defaults apply
(8 h office / branch day, 9 h plant day, 10 min grace).

> **Upgrading an existing installation?** Run `python manage.py migrate`, then press
> **Policy Settings → Restore defaults** (or type your own values) and
> `python manage.py recalculate_attendance` – the database keeps its old values until you do.

> **Keep a safe copy of `.env`.** It holds the encryption keys. Without them, encrypted data and
> backups cannot be read by anyone – including you.

**Using PostgreSQL:** `pip install "psycopg[binary]"`, set
`DATABASE_URL=postgres://user:password@host:5432/hrm` in `.env`, then `python manage.py migrate`.

---

## 10. Management commands

| Command | Purpose |
|---|---|
| `backup_database --keep 30` | Encrypted backup, keeps the newest 30 |
| `decrypt_backup <file>.enc --out restored.sqlite3` | Restore a backup |
| `rotate_encryption_keys` | Re-encrypt all data with the newest key |
| `generate_payroll` | Generate payroll for a month |
| `email_salary_slips` | E-mail payslips |
| `sync_biometric` | Pull punches from the configured biometric provider |
| `build_attendance_from_punches` | Turn raw punches into attendance days |
| `recalculate_attendance` | Re-apply the current rules to past attendance |
| `generate_employee_accounts` | Create employee-portal logins |
| `setup_hr_roles` | Create / refresh the HR role groups |

Run them with `python manage.py <command>`; schedule them with Windows Task Scheduler or cron.

---

## 11. Testing

```bash
python manage.py test app
```

352 tests live in `app/tests/` (separate from the app code) and cover the attendance rules engine,
payroll, the default policy values (8 h / 9 h days, overtime thresholds) and **Restore defaults**,
encryption, security hardening, rate limiting, the audit log, the punch-log and ATTLOG importers
(including the shipped sample files), biometric handling, hiring, holidays, remote work and the
code-separation rules (`test_code_separation.py`).

The rules-engine tests use their own example organisation (`EXAMPLE_ORG_RULES` in
`test_rules_v2.py`), so they prove the engine follows *whatever* the policy says rather than
depending on the defaults.

---

## 12. Roadmap

* Work-delegation module (tasks, sub-processes, planned vs actual dates) sharing the same login
* HR-rules help chatbot for employees using semantic search over the rules (no paid LLM)

---

## 13. Credits and licences

**BeeProton PeopleDesk** – designed and developed by
**Bablu Kumar Jha** · [GitHub](https://github.com/bablukumarjha) · [Website](https://www.beeprotonai.info/)

Bundled third-party files in `static/vendor/` (licences included there):
Bootstrap 5.3 (MIT), Bootstrap Icons 1.11 (MIT), Geist and Geist Mono (SIL Open Font License),
Instrument Serif (SIL Open Font License).

The BeeProton logo and the developer photo are the author's own and are not covered by any open-source licence.

© 2026 Bablu Kumar Jha. All rights reserved unless a `LICENSE` file in this repository states otherwise.
