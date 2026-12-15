<p align="center">
  <img src="static/app/img/logo.png" alt="BeeProton AI" width="420">
</p>

# BeeProton AI – Employee & Payroll Management Software

**Designed and developed by Bablu Kumar Jha**
GitHub: <https://github.com/bablukumarjha> · Website: <https://www.beeprotonai.info/>

Employees, attendance (Excel import + biometric devices), leave, work-from-home,
payroll and salary slips, advances/loans, bonus, holidays, recruitment and an
employee self-service portal – in one secure web application (Python / Django).

No organisation data is built in. Your organisation name, logo, locations,
shifts and HR rules are set by you (`.env` + **HR Rules** page).

HR rule details: see **HR_RULES.md**.

---

## 1. Install (Windows or Linux, all free)

```bash
python -m venv .venv
.venv\Scripts\activate            # Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt

python setup_env.py               # creates .env with new random secret keys
# edit .env: ORG_NAME, DJANGO_ALLOWED_HOSTS, email passwords ...

python manage.py migrate          # creates the database + HR role groups
python manage.py createsuperuser
python manage.py collectstatic    # once per update (fast, cached static files)
python manage.py runserver 0.0.0.0:8000
```

Then: **HR Rules** → organisation name, locations, timings, payroll rules.
Salary slips print the logo set by `ORG_LOGO` in `.env` (default: the BeeProton AI logo).

Run the automated checks any time: `python manage.py test app` (tests live in `app/tests/`).

> **Back up `.env`** (password manager / safe USB). The encryption keys are in it.
> Without them the encrypted data and backups cannot be read by anyone – including you.

---

## 2. Project structure

HTML, CSS and JavaScript are kept in separate files – templates contain **no**
`<style>`, no `style="..."`, no inline `<script>` and no `onclick=` handlers
(an automated test checks this). Behaviour is declared with `data-*` attributes
and wired up by `static/app/js/core.js`.

```
BeeProton_AI/
├── manage.py
├── setup_env.py               # creates .env with random secret keys
├── .env.example               # every setting, documented
├── requirements.txt
├── beeproton/                 # Django project: settings, urls, wsgi/asgi, .env loader
├── app/                       # the application
│   ├── branding.py            # product name, version, developer credit (one place)
│   ├── models.py  views*.py  forms*.py  urls.py  admin.py
│   ├── crypto.py  fields.py  storage.py   # encryption at rest
│   ├── security.py            # security headers, idle timeout, upload checks
│   ├── services/              # payroll, attendance import, biometric, backups, email
│   ├── management/commands/   # backup_database, decrypt_backup, rotate_encryption_keys ...
│   ├── migrations/
│   ├── templates/
│   │   ├── app/base.html          # app shell (sidebar, top bar, footer)
│   │   ├── app/auth_base.html     # sign-in screens
│   │   ├── app/partials/          # sidebar, footer, messages, form fields ...
│   │   ├── app/*.html             # one template per page (markup only)
│   │   └── admin/                 # admin console branding
│   └── tests/                 # automated tests (python manage.py test app)
└── static/
    ├── app/css/
    │   ├── tokens.css         # colours, font, radius, shadow  <- change the theme here
    │   ├── base.css           # typography + Bootstrap component look
    │   ├── layout.css         # sidebar, top bar, content, footer
    │   ├── utilities.css      # small helper classes
    │   ├── auth.css  admin.css
    │   ├── components/        # shared by several pages (recruitment, work-from-home)
    │   └── pages/             # one file per page, same name as its template
    ├── app/js/
    │   ├── core.js            # confirmations, auto-submit, bars, mobile menu
    │   └── pages/             # one file per page, same name as its template
    ├── app/img/               # BeeProton AI logo, mark, favicon
    └── vendor/                # Bootstrap, Bootstrap Icons, Plus Jakarta Sans (self-hosted, no CDN)
```

A page links its own files in its template:

```django
{% block extra_css %}<link rel="stylesheet" href="{% static 'app/css/pages/payroll.css' %}">{% endblock %}
{% block extra_js %}<script src="{% static 'app/js/pages/payroll.js' %}" defer></script>{% endblock %}
```

Data a script needs comes from `data-*` attributes or Django's `json_script` – never
from template tags inside JavaScript.

---

## 3. Security features

| Area | What is in place |
|---|---|
| Secrets | Only in `.env` (never in code or the database): Django secret key, encryption keys, SMTP app passwords, biometric API password/key, inbound API key. The app refuses to start without them. |
| Encryption at rest | Mobile numbers, emergency contact, email, addresses, date of birth and exit remarks of employees, and candidate mobile/email, are encrypted (Fernet: AES + HMAC) before they reach the database. Uploaded import files and database backups are encrypted on disk too. |
| Search on encrypted data | A keyed hash ("blind index") of each mobile number allows searching by the **full number** in any format (`+91 98200 11111`, `09820011111` …). Partial-number search is no longer possible – by design. |
| Key rotation | New key first in `FIELD_ENCRYPTION_KEYS`, then `python manage.py rotate_encryption_keys`. |
| Passwords | Argon2 hashing, min. 10 characters, common/numeric passwords refused. |
| Brute force | Login lockout per username (5 tries) and per IP (30 tries), 15 min. Covers HR, employee and admin logins. |
| Sessions | Expire at browser close, after `SESSION_HOURS`, and after `SESSION_IDLE_MINUTES` without activity. HttpOnly + SameSite cookies, `Secure`/`__Secure-` cookies with HTTPS. |
| Browser protection | Strict Content-Security-Policy (only files from this site; no inline code, no CDN), no framing (clickjacking), nosniff, strict referrer, Permissions-Policy, COOP/CORP, `no-store` on all pages with personal/salary data, HSTS + HTTPS redirect when `DJANGO_HTTPS=1`. |
| Admin | Django admin at a secret path (`ADMIN_URL`), unreachable from employee-portal sessions. Backup/download pages are superuser-only. |
| Audit log | Who changed what, when and from which IP. Encrypted personal data is shown as "(hidden)", passwords as "(changed)". `X-Forwarded-For` is trusted only behind a proxy (`DJANGO_BEHIND_PROXY=1`). |
| Uploads | Size limit (`MAX_UPLOAD_MB`), extension + content checks, private folder never served over HTTP, files saved with owner-only permissions. |
| Logs | `logs/hrm.log` (rotated) for errors and security events; personal data is not logged. |

Production check: `python manage.py check --deploy` (with `DJANGO_HTTPS=1`).

---

## 4. Database, indexing and scaling

* **SQLite** (default) runs in WAL mode with immediate transactions and a busy timeout,
  so several HR users can work at once without "database is locked" errors.
* **PostgreSQL** for bigger installations: `pip install "psycopg[binary]"`, then
  `DATABASE_URL=postgres://user:pass@host:5432/hrm` in `.env`, `python manage.py migrate`.
  Connections are re-used (`DB_CONN_MAX_AGE`) with health checks.
* **Indexes** on every common filter: employee (location+active, employment type+active,
  designation, exit date, name, joining date, mobile hash), attendance (date+status,
  review flag, employee+source), payroll (year+month+status), leave and WFH
  (employee+status+start, status+dates), advances, status log, shift roster,
  audit log (record+time, user+time) and candidates (status+date, agency+date).
* **Several workers**: set `CACHE_URL=redis://…` (or `CACHE_URL=db` + `python manage.py createcachetable`)
  so login lockout counters and cached settings are shared, then run e.g.
  `waitress-serve --port=8000 beeproton.wsgi:application` (Windows) or `gunicorn beeproton.wsgi -w 4` (Linux)
  behind nginx/IIS with HTTPS.
* Static files are served by WhiteNoise (compressed, cache-busting file names, long cache) – no extra
  web server and no internet/CDN needed, so it also works on an office network without internet.

---

## 5. Backups

* Django admin → **Data backup & download** → *Create backup now*, or scheduled:
  `python manage.py backup_database --keep 30` (Windows Task Scheduler / cron).
* Backups are encrypted (`.sqlite3.enc`, or `.json.enc` for PostgreSQL/MySQL).
* Restore: `python manage.py decrypt_backup backups/<file>.enc --out restored.sqlite3`,
  stop the server, replace `db.sqlite3`, start again.

---

## 6. Moving data from an older (unencrypted) installation

This edition starts with a fresh database schema. To bring old data across:
export it from the old system (`python manage.py dumpdata app auth.user auth.group --natural-foreign > old.json`),
remove columns that no longer exist (SMTP / API passwords – put those in `.env`), load it here with
`python manage.py loaddata old.json`, then run `python manage.py rotate_encryption_keys` once to encrypt
all personal data and build the mobile-number search index.

---

## 7. Credits & licences

**BeeProton AI Employee & Payroll Management Software** – designed and developed by
**Bablu Kumar Jha** ([GitHub](https://github.com/bablukumarjha) · [Website](https://www.beeprotonai.info/)).

Bundled third-party files (in `static/vendor/`, licences included there):
Bootstrap 5.3 (MIT), Bootstrap Icons 1.11 (MIT), Plus Jakarta Sans (SIL Open Font License).
