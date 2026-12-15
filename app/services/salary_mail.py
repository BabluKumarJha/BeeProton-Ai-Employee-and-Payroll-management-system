"""
Email payslips.

* Payroll staff  -> sent from the organisation email (Policy Settings -> "Payroll staff" email),
              slip with logo, organisation name and address.
* Contract staff -> sent from the second email (Policy Settings -> "Contract staff"),
              plain slip and plain email text: no organisation name, logo or address.

Works with any SMTP account. Free option: a Gmail / Google Workspace account
with 2-step verification and an "App Password" (smtp.gmail.com, port 587, TLS).

The SMTP passwords are secrets: they are read from the .env file
(ONROLL_EMAIL_PASSWORD / OFFROLL_EMAIL_PASSWORD), never from the database.
"""

import calendar
import logging

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.utils import timezone

from app import branding  # noqa: E402

logger = logging.getLogger(__name__)


def build_slip_pdf(employee, summary, policy):
    """PDF bytes - plain (no company details) for contract staff."""
    from app.salary_slip_pdf import render_salary_slip_pdf

    return render_salary_slip_pdf(
        employee,
        summary,
        company_name=policy.display_name,
        company_tagline=policy.company_tagline,
        company_address=policy.company_address,
        plain=employee.is_off_roll,
    ).getvalue()


def _account(policy, off_roll):
    prefix = "offroll" if off_roll else "onroll"
    return {
        "host": getattr(policy, f"{prefix}_email_host") or "smtp.gmail.com",
        "port": getattr(policy, f"{prefix}_email_port") or 587,
        "user": (getattr(policy, f"{prefix}_email_user") or "").strip(),
        "password": getattr(settings, f"{prefix.upper()}_EMAIL_PASSWORD", "") or "",
        "use_tls": getattr(policy, f"{prefix}_email_use_tls"),
        "sender": (getattr(policy, f"{prefix}_sender_name") or "").strip(),
    }


def account_ready(policy, off_roll):
    acc = _account(policy, off_roll)
    return bool(acc["user"] and acc["password"])


def _connection(acc):
    use_tls = bool(acc["use_tls"]) and int(acc["port"]) != 465
    return get_connection(
        host=acc["host"],
        port=int(acc["port"]),
        username=acc["user"],
        password=acc["password"],
        use_tls=use_tls,
        use_ssl=int(acc["port"]) == 465,
        timeout=30,
        fail_silently=False,
    )


def _message(employee, summary, policy, acc, pdf, connection):
    month_label = f"{calendar.month_name[summary.month]} {summary.year}"
    first_name = (employee.name or "").split(" ")[0] or employee.name

    if employee.is_off_roll:
        sender_name = acc["sender"] or "Salary Slip"
        subject = f"Payslip - {month_label}"
        body = (
            f"Dear {first_name},\n\n"
            f"Please find attached your payslip for {month_label}.\n"
            f"Net payable: Rs. {summary.final_payable:,.2f}\n\n"
            "This is an automated email.\n"
            f"\n--\nSent by {branding.PRODUCT_FULL_NAME}\n"
        )
    else:
        company = policy.display_name or ""
        sender_name = acc["sender"] or company or "HR"
        subject = f"Payslip - {month_label} - {company}".rstrip(" -")
        body = (
            f"Dear {first_name},\n\n"
            f"Please find attached your payslip for {month_label}.\n"
            f"Net payable: Rs. {summary.final_payable:,.2f}\n\n"
            "For any query, please contact HR.\n\n"
            f"Regards,\nHR Department\n{company}\n"
            f"\n--\nSent by {branding.PRODUCT_FULL_NAME}\n"
            f"{branding.CREDIT_LINE} - {branding.DEVELOPER_WEBSITE}\n"
        )

    message = EmailMessage(
        subject=subject,
        body=body,
        from_email=f"{sender_name} <{acc['user']}>" if acc["user"] else None,
        to=[employee.email],
        connection=connection,
    )
    message.attach(
        f"salary_slip_{employee.emp_id}_{summary.year}_{summary.month:02d}.pdf",
        pdf,
        "application/pdf",
    )
    return message


def send_salary_slips(payrolls, policy=None, only_unsent=False):
    """
    Email the slip for each Payroll row. Returns a report dict:
    {"sent": n, "no_email": [...], "not_configured": [...], "failed": [...], "skipped": n}
    """
    from app.models import HRPolicy
    from app.services.payroll import calculate_payroll

    policy = policy or HRPolicy.get_solo()
    report = {"sent": 0, "skipped": 0, "no_email": [], "not_configured": [], "failed": []}

    connections = {}
    try:
        for payroll in payrolls:
            employee = payroll.employee
            if only_unsent and payroll.slip_emailed_at:
                report["skipped"] += 1
                continue
            if not employee.email:
                report["no_email"].append(employee.emp_id)
                continue

            off_roll = employee.is_off_roll
            acc = _account(policy, off_roll)
            if not (acc["user"] and acc["password"]):
                report["not_configured"].append(employee.emp_id)
                continue

            try:
                if off_roll not in connections:
                    conn = _connection(acc)
                    conn.open()
                    connections[off_roll] = conn
                summary = calculate_payroll(employee, payroll.year, payroll.month, policy=policy)
                pdf = build_slip_pdf(employee, summary, policy)
                _message(employee, summary, policy, acc, pdf, connections[off_roll]).send()
            except Exception as exc:  # noqa: BLE001 - report and continue with the rest
                logger.exception("Payslip email failed for %s", employee.emp_id)
                report["failed"].append(f"{employee.emp_id}: {type(exc).__name__}")
                if off_roll in connections and getattr(connections[off_roll], "connection", True) is None:
                    connections.pop(off_roll, None)
                continue

            payroll.slip_emailed_at = timezone.now()
            type(payroll).objects.filter(pk=payroll.pk).update(slip_emailed_at=payroll.slip_emailed_at)
            report["sent"] += 1
    finally:
        for conn in connections.values():
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
    return report
