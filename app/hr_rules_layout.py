"""
Layout of the Policy Settings page: which HRPolicy fields go in which tab and box.

Each tab has a key (used in the URL: /hr-rules/?tab=<key>), a label, an icon,
a short intro line and its boxes ("sections"). A field is (name, label);
label None keeps the field's own label. Every HRPolicy form field must be in
exactly one tab - tests check this, so a new field is never left off the page
(a field missing from the page would be blanked on save).

Tabs without "sections" (locations, shift-rules, apply) are drawn by their
own block in hr_rules.html.
"""

# Help text shown on this page instead of the model's help text.
HELP_OVERRIDES = {
    "bonus_payout": (
        "Joining anniversary = no fixed month: each employee gets the bonus in the month "
        "they complete every year of service (joined 22 Aug 2025 -> paid with the Aug 2026 "
        "salary, then every August)."
    ),
    "bonus_eligibility_months": "First bonus only after this much service (12 = one full year).",
}

# Field shown only while another field has a given value: {field: (controller, value)}.
SHOW_IF = {
    "bonus_payout_month": ("bonus_payout", "FIXED_MONTH"),
}

HR_RULE_TABS = [
    {
        "key": "head-office",
        "label": "Main office",
        "icon": "bi-building",
        "intro": "Office staff: fixed office hours (default 8 hours a day), a fixed weekly off and company holidays off.",
        "note": "Office start / end time is set in the Locations & timings tab. Leave the half-day split blank to use the middle of the office day.",
        "sections": [
            {
                "title": "Timing & weekly off",
                "fields": [
                    ("office_grace_minutes", "Daily grace (minutes)"),
                    ("office_weekly_off_day", "Weekly off"),
                ],
            },
            {
                "title": "Late coming / early going",
                "fields": [
                    ("late_marks_per_half_day", "Late / early marks per half-day cut"),
                    ("office_permissions_per_month", "Permissions per month"),
                    ("office_permission_minutes", "Permission length (minutes)"),
                ],
            },
            {
                "title": "Half day",
                "fields": [
                    ("office_half_day_split", "Half-day split time"),
                    ("office_half_day_after_minutes", "Half day if late / early by more than (minutes)"),
                ],
            },
            {
                "title": "Work from home",
                "fields": [
                    ("wfh_attendance_mode", "Work from home attendance"),
                ],
            },
        ],
    },
    {
        "key": "outlet-factory",
        "label": "Branch & plant",
        "icon": "bi-shop",
        "intro": "Branch / store and plant / site staff: shift work (defaults: 8 hours branch, 9 hours plant) with rotational offs.",
        "note": (
            "No fixed weekly off. Paid offs are earned by days worked (default: one paid off per 6 days, "
            "up to 4 a month). All values differ from organisation to organisation - set your own."
        ),
        "sections": [
            {
                "title": "Shifts & paid offs",
                "fields": [
                    ("ops_shift_hours", "Branch / store: daily working hours"),
                    ("plant_shift_hours", "Plant / site: daily working hours"),
                    ("ops_paid_offs_per_month", "Paid offs per month"),
                    ("ops_days_per_paid_off", "Days worked per paid off"),
                    ("ops_overtime", "Pay overtime on monthly hours"),
                    ("ops_holidays_off", "Company holidays are off"),
                ],
            },
            {
                "title": "Late coming / early going",
                "fields": [
                    ("ops_grace_minutes", "Daily grace (minutes)"),
                    ("ops_late_fine", "Late / early fine (Rs. per day)"),
                ],
            },
            {
                "title": "Middle shift (all branches)",
                "fields": [
                    ("ops_middle_shift_start", "Start"),
                    ("ops_middle_shift_end", "End"),
                ],
            },
            {
                "title": "Plant (24 hours)",
                "fields": [
                    ("factory_missing_punch_hours", "Hours for a missing-punch half day"),
                    ("factory_max_shift_hours", "Longest shift (hours)"),
                    ("factory_break_minutes", "Break gap (minutes)"),
                ],
            },
        ],
    },
    {
        "key": "locations",
        "label": "Locations & timings",
        "icon": "bi-geo-alt",
        "intro": "Type of each location and shop opening / closing times.",
    },
    {
        "key": "attendance",
        "label": "Attendance",
        "icon": "bi-calendar-check",
        "intro": "How worked hours turn into Present, Half Day or Absent.",
        "sections": [
            {
                "title": "Day status",
                "fields": [
                    ("half_day_below_hours", None),
                    ("absent_below_hours", None),
                    ("missing_punch_action", None),
                ],
            },
            {
                "title": "Weekly offs & missing days",
                "fields": [
                    ("trust_device_weekly_off", None),
                    ("sandwich_rule", None),
                    ("unmarked_days_as_absent", None),
                ],
            },
        ],
    },
    {
        "key": "late-overtime",
        "label": "Late & overtime",
        "icon": "bi-alarm",
        "intro": "General late-coming and extra-work rules used by shift rules.",
        "sections": [
            {
                "title": "Late coming",
                "fields": [
                    ("late_minutes_from_shift_start", None),
                    ("per_minute_late_deduction", None),
                ],
            },
            {
                "title": "Extra work",
                "fields": [
                    ("weekly_off_work", None),
                    ("pay_overtime", None),
                ],
            },
        ],
    },
    {
        "key": "salary",
        "label": "Salary & statutory",
        "icon": "bi-cash-coin",
        "intro": "Per-day rate, PT, ESIC and the company details on payslips.",
        "sections": [
            {
                "title": "Salary days",
                "fields": [
                    ("salary_days_basis", None),
                    ("fixed_salary_days", None),
                ],
            },
            {
                "title": "Statutory",
                "fields": [
                    ("pt_mode", None),
                    ("pt_february_amount", None),
                    ("esic_wage_limit", None),
                ],
            },
            {
                "title": "Organisation details (menu and payslips)",
                "fields": [
                    ("company_name", None),
                    ("company_tagline", None),
                    ("company_address", None),
                ],
            },
        ],
    },
    {
        "key": "bonus-leave",
        "label": "Bonus & leave",
        "icon": "bi-gift",
        "intro": "Yearly bonus and leave quotas.",
        "sections": [
            {
                "title": "Bonus",
                "fields": [
                    ("bonus_payout", "When is bonus paid"),
                    ("bonus_eligibility_months", "Service needed for bonus (months)"),
                    ("bonus_months_of_ctc", None),
                    # Only used for the "fixed month" option - hidden otherwise.
                    ("bonus_payout_month", "Fixed payout month (1-12)"),
                ],
            },
            {
                "title": "Leave quotas (per year)",
                "fields": [
                    ("casual_leave_quota", "Casual leave"),
                    ("sick_leave_quota", "Sick leave"),
                    ("earned_leave_quota", "Earned leave"),
                ],
            },
        ],
    },
    {
        "key": "email",
        "label": "Payslip email",
        "icon": "bi-envelope",
        "intro": "Email accounts used to send payslips.",
        "note": (
            "Free with Gmail / Google Workspace: turn on 2-step verification, then create an "
            "App Password (Google Account > Security > App passwords). For safety the passwords "
            "are NOT saved here: put them in the server's .env file as ONROLL_EMAIL_PASSWORD and "
            "OFFROLL_EMAIL_PASSWORD, then restart. Server smtp.gmail.com, port 587, TLS on. "
            "Employees need an email on their profile."
        ),
        "sections": [
            {
                "title": "Payroll staff - organisation email, slip with organisation details",
                "fields": [
                    ("onroll_email_user", "Organisation email address"),
                    ("onroll_sender_name", "Sender name"),
                    ("onroll_email_host", "SMTP server"),
                    ("onroll_email_port", "SMTP port"),
                    ("onroll_email_use_tls", "Use TLS"),
                ],
            },
            {
                "title": "Contract staff - second email, plain slip, no organisation details",
                "fields": [
                    ("offroll_email_user", "Second email address"),
                    ("offroll_sender_name", "Sender name"),
                    ("offroll_email_host", "SMTP server"),
                    ("offroll_email_port", "SMTP port"),
                    ("offroll_email_use_tls", "Use TLS"),
                ],
            },
        ],
    },
    {
        "key": "shift-rules",
        "label": "Shift rules",
        "icon": "bi-clock-history",
        "intro": "All shift timings, grace and overtime settings (read only here).",
    },
    {
        "key": "apply",
        "label": "Apply to attendance",
        "icon": "bi-arrow-repeat",
        "intro": "Recalculate already-imported days with the current rules.",
        "needs_edit": True,
    },
]

# Tabs whose inputs are part of the main "Save Policy Settings" form.
FORM_TABS = {tab["key"] for tab in HR_RULE_TABS if tab.get("sections")} | {"locations"}
TAB_KEYS = [tab["key"] for tab in HR_RULE_TABS]
DEFAULT_TAB = TAB_KEYS[0]


def all_layout_fields():
    return [name for tab in HR_RULE_TABS for sec in tab.get("sections", []) for name, _ in sec["fields"]]


def build_tabs(form, location_formset=None, can_edit=True):
    """Tabs for the template, with bound fields, short labels and error flags."""
    tabs = []
    for tab in HR_RULE_TABS:
        if tab.get("needs_edit") and not can_edit:
            continue
        sections = []
        has_errors = False
        for sec in tab.get("sections", []):
            rows = []
            for name, label in sec["fields"]:
                bound = form[name]
                if bound.errors:
                    has_errors = True
                widget = bound.field.widget
                show_if = SHOW_IF.get(name)
                hidden = False
                if show_if:
                    controller, wanted = show_if
                    hidden = str(form[controller].value() or "") != wanted
                rows.append({
                    "field": bound,
                    "label": label or bound.label,
                    "help": HELP_OVERRIDES.get(name, bound.help_text),
                    "is_check": getattr(widget, "input_type", "") == "checkbox",
                    "is_wide": widget.__class__.__name__ == "Textarea",
                    "show_if": show_if,
                    "hidden": hidden,
                })
            sections.append({"title": sec["title"], "rows": rows})
        if tab["key"] == "locations" and location_formset is not None:
            has_errors = any(f.errors for f in location_formset.forms) or bool(
                location_formset.non_form_errors()
            )
        tabs.append({
            **{k: v for k, v in tab.items() if k != "sections"},
            "sections": sections,
            "has_errors": has_errors,
            "in_form": tab["key"] in FORM_TABS,
        })
    return tabs


def pick_tab(requested, tabs):
    """The tab to open: first tab with errors, else the requested one, else the first."""
    for tab in tabs:
        if tab["has_errors"]:
            return tab["key"]
    keys = [t["key"] for t in tabs]
    return requested if requested in keys else keys[0]
