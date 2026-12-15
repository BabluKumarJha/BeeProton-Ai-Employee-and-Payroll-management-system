"""
Product identity - BeeProton PeopleDesk (people, attendance and payroll).

Shown on every page (sidebar, login screens, footer), in the Django admin,
on payslips and in salary-slip emails. Change it here only.
"""

PRODUCT_NAME = "BeeProton PeopleDesk"
PRODUCT_NAME_MAIN = "BeeProton"   # shown in the display font ...
PRODUCT_NAME_ACCENT = "PeopleDesk"  # ... and this part in amber italics
PRODUCT_TAGLINE = "People, Attendance & Payroll"
PRODUCT_FULL_NAME = f"{PRODUCT_NAME} – {PRODUCT_TAGLINE}"
PRODUCT_VERSION = "2.0.0"

# Brand images (paths inside static/)
PRODUCT_LOGO = "app/img/beeproton-logo.webp"   # BP shield logo (from beeprotonai.info)
PRODUCT_ICON = "app/img/favicon.svg"           # bee mark used as the browser icon

DEVELOPER_NAME = "Bablu Kumar Jha"
DEVELOPER_ROLE = "Data Scientist & Django Developer"
DEVELOPER_PHOTO = "app/img/developer.jpg"
DEVELOPER_GITHUB = "https://github.com/bablukumarjha"
DEVELOPER_WEBSITE = "https://www.beeprotonai.info/"

CREDIT_LINE = f"Designed and developed by {DEVELOPER_NAME}"


def website_label():
    return DEVELOPER_WEBSITE.split("//", 1)[-1].rstrip("/")


def github_label():
    return DEVELOPER_GITHUB.split("//", 1)[-1].rstrip("/")


def as_context():
    return {
        "product_name": PRODUCT_NAME,
        "product_name_main": PRODUCT_NAME_MAIN,
        "product_name_accent": PRODUCT_NAME_ACCENT,
        "product_tagline": PRODUCT_TAGLINE,
        "product_full_name": PRODUCT_FULL_NAME,
        "product_version": PRODUCT_VERSION,
        "product_logo": PRODUCT_LOGO,
        "product_icon": PRODUCT_ICON,
        "developer_name": DEVELOPER_NAME,
        "developer_role": DEVELOPER_ROLE,
        "developer_photo": DEVELOPER_PHOTO,
        "developer_github": DEVELOPER_GITHUB,
        "developer_github_label": github_label(),
        "developer_website": DEVELOPER_WEBSITE,
        "developer_website_label": website_label(),
        "credit_line": CREDIT_LINE,
    }
