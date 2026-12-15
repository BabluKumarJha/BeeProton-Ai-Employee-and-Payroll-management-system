"""
Payslip PDF rendering - BeeProton PeopleDesk.

The PDF is built entirely in an in-memory BytesIO buffer and streamed
straight back in the HTTP response - at no point does a .pdf file get
written to the server's filesystem. That matters for two reasons:
  1. No stale/leftover payslip files accumulating on disk that someone
     could stumble onto later via a misconfigured static/media route.
  2. The numbers on the PDF are always freshly computed from the current
     database state at request time - there's no "cached" PDF that could
     go out of date if attendance gets corrected after the fact.
"""

import io
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    HRFlowable,
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app import branding


INK = colors.HexColor("#1C2321")
INK_SOFT = colors.HexColor("#5B6560")
BORDER = colors.HexColor("#E3E6E1")
GREEN = colors.HexColor("#3D5A45")
GREEN_SOFT = colors.HexColor("#E9EFE8")
BG = colors.HexColor("#F6F7F5")
def _brand_color():
    """Accent colour of the slip (ORG_BRAND_COLOR in .env, e.g. #4A21AA)."""
    from django.conf import settings

    value = getattr(settings, "ORG_BRAND_COLOR", "") or "#4A21AA"
    try:
        return colors.HexColor(value)
    except ValueError:
        return colors.HexColor("#4A21AA")

def _logo_path():
    """Organisation logo (ORG_LOGO in .env, a path inside static/)."""
    from django.conf import settings

    rel = getattr(settings, "ORG_LOGO", "app/img/logo.png") or ""
    base = (Path(settings.BASE_DIR) / "static").resolve()
    path = (base / rel).resolve()
    return path if path.is_relative_to(base) else base / "app" / "img" / "logo.png"


def _logo_flowable(max_width=46 * mm, max_height=27 * mm):
    LOGO_PATH = _logo_path()
    if not LOGO_PATH.exists():
        return None
    try:
        reader = ImageReader(str(LOGO_PATH))
        w, h = reader.getSize()
        scale = min(max_width / w, max_height / h)
        return Image(str(LOGO_PATH), width=w * scale, height=h * scale, mask="auto")
    except Exception:  # noqa: BLE001 - a broken logo must never block a payslip
        return None


def render_salary_slip_pdf(
    employee,
    payroll,
    company_name: str = "",
    company_tagline: str = "",
    company_address: str = "",
    plain: bool = False,
) -> io.BytesIO:
    """
    plain=True -> contract slip: no logo, company name, tagline, address
    or company mention anywhere on the slip.
    """
    buffer = io.BytesIO()
    if plain:
        company_name = company_tagline = company_address = ""

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        title=f"Salary Slip - {employee.emp_id} - {payroll.month_name} {payroll.year}",
        creator=branding.PRODUCT_FULL_NAME,
        producer=f"{branding.PRODUCT_NAME} {branding.PRODUCT_VERSION}",
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "SlipTitle", parent=styles["Heading1"],
        fontSize=16, textColor=INK, spaceAfter=2, fontName="Helvetica-Bold",
    )
    company_style = ParagraphStyle(
        "Company", parent=styles["Normal"],
        fontSize=10, textColor=INK_SOFT, spaceAfter=10,
    )
    section_style = ParagraphStyle(
        "Section", parent=styles["Heading2"],
        fontSize=11, textColor=INK, spaceBefore=12, spaceAfter=6,
        fontName="Helvetica-Bold",
    )
    footer_style = ParagraphStyle(
        "Footer", parent=styles["Normal"],
        fontSize=8, textColor=INK_SOFT, spaceBefore=14,
    )

    company_name_style = ParagraphStyle(
        "CompanyName", parent=styles["Normal"],
        fontSize=15, leading=18, textColor=_brand_color(), fontName="Helvetica-Bold",
        alignment=2,
    )
    company_line_style = ParagraphStyle(
        "CompanyLine", parent=styles["Normal"],
        fontSize=8.5, leading=11, textColor=INK_SOFT, alignment=2,
    )
    slip_title_style = ParagraphStyle(
        "SlipTitleRight", parent=title_style,
        fontSize=12, leading=15, alignment=2, spaceBefore=6, textColor=INK,
    )

    elements = []

    # ---- Header: logo left, full company name right ----
    right = []
    if company_name:
        right.append(Paragraph(escape(company_name), company_name_style))
    if company_tagline:
        right.append(Paragraph(escape(company_tagline), company_line_style))
    if company_address:
        right.append(Paragraph(escape(company_address).replace("\n", "<br/>"), company_line_style))
    right.append(Paragraph(
        f"Salary Slip &ndash; {payroll.month_name} {payroll.year}", slip_title_style,
    ))

    logo = None if plain else _logo_flowable()
    header = Table(
        [[logo or "", right]],
        colWidths=[52 * mm, 122 * mm],
    )
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    elements.append(header)
    elements.append(Spacer(1, 6))
    elements.append(HRFlowable(width="100%", thickness=1.2, color=_brand_color(), spaceAfter=10))

    # ---- Employee info block ----
    emp_info = [
        ["Employee Name", employee.name, "Employee ID", employee.emp_id],
        ["Designation", employee.designation or "-", "Location", str(employee.location or "-")],
        [
            "Joining Date",
            employee.joining_date.strftime("%d %b %Y") if employee.joining_date else "-",
            "Staff Type",
            f"{payroll.get('staff_group_label', '-')} / "
            f"{'Contract staff' if payroll.get('is_off_roll') else 'Payroll staff'}",
        ],
        ["Days in Month", str(payroll.days_in_month), "Paid Days", f"{payroll.paid_days:g} / {payroll.salary_days:g}"],
        [
            "LOP Days", f"{payroll.lop_days:g}",
            "Late / Early Marks", f"{payroll.late_marks} / {payroll.get('early_marks', 0)}",
        ],
        [
            "Present / Half Day", f"{payroll.present_days} / {payroll.half_day_absent_days}",
            "Absent / Missing Punch", f"{payroll.full_day_absent_days} / {payroll.missing_punch_days}",
        ],
    ]
    if payroll.get("staff_group") == "OPS" and not payroll.get("no_attendance"):
        emp_info.append([
            "Days Worked (credited)", f"{payroll.credited_days:g}",
            "Paid Offs Earned", f"{payroll.earned_offs} / {payroll.max_paid_offs}",
        ])
        emp_info.append([
            "Hours (worked + offs)", f"{payroll.credited_hours:g} h",
            "Overtime Hours", f"{payroll.overtime_hours:g} h (above {payroll.ot_threshold_hours:g} h)",
        ])
    elif payroll.get("permissions_used"):
        emp_info.append([
            "Late Permission Used", str(payroll.permissions_used),
            "Marks Counted", str(payroll.effective_late_marks),
        ])

    info_table = Table(emp_info, colWidths=[38 * mm, 52 * mm, 40 * mm, 50 * mm])
    info_table.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, 0), (0, -1), INK_SOFT),
        ("TEXTCOLOR", (2, 0), (2, -1), INK_SOFT),
        ("TEXTCOLOR", (1, 0), (1, -1), INK),
        ("TEXTCOLOR", (3, 0), (3, -1), INK),
        ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
        ("FONTNAME", (3, 0), (3, -1), "Helvetica-Bold"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, BORDER),
        ("BACKGROUND", (0, 0), (-1, -1), BG),
    ]))
    elements.append(info_table)

    # ---- Earnings / Deductions ----
    elements.append(Paragraph("Earnings &amp; Deductions", section_style))

    earnings = [
        ("Monthly Salary (CTC)", payroll.monthly_salary),
    ]
    if payroll.off_work_pay:
        earnings.append((f"Weekly-off / Holiday Work ({payroll.extra_days:g} d)", payroll.off_work_pay))
    if payroll.overtime_pay:
        earnings.append((f"Overtime ({payroll.overtime_hours:g} h)", payroll.overtime_pay))
    if payroll.bonus_amount:
        earnings.append(("Bonus", payroll.bonus_amount))

    deductions = [
        (f"Attendance / LOP ({payroll.lop_days:g} d)", payroll.attendance_deduction),
    ]
    if payroll.pf_deduction:
        deductions.append(("PF", payroll.pf_deduction))
    if payroll.esic_deduction:
        deductions.append((f"ESIC ({payroll.esic_percent:g}%)", payroll.esic_deduction))
    if payroll.pt_deduction:
        deductions.append(("Professional Tax", payroll.pt_deduction))
    if payroll.late_penalty_amount:
        deductions.append(("Late / Early Penalty", payroll.late_penalty_amount))
    if payroll.get("late_fine"):
        deductions.append(
            (f"Late/Early Fine ({payroll.get('marks_total', payroll.late_marks)} x Rs.{payroll.late_fine_per_day:g})", payroll.late_fine)
        )
    for line in payroll.get("advance_lines") or []:
        deductions.append((f"{line['label']} recovery", line["amount"]))

    earnings_rows = [["Earnings", "Amount (Rs.)", "Deductions", "Amount (Rs.)"]]
    for i in range(max(len(earnings), len(deductions))):
        e = earnings[i] if i < len(earnings) else ("", None)
        d = deductions[i] if i < len(deductions) else ("", None)
        earnings_rows.append([
            e[0], "" if e[1] is None else f"{e[1]:,.2f}",
            d[0], "" if d[1] is None else f"{d[1]:,.2f}",
        ])
    earnings_rows.append([
        "Total Earnings", f"{payroll.total_earnings:,.2f}",
        "Total Deductions", f"{payroll.total_deductions:,.2f}",
    ])

    ed_table = Table(earnings_rows, colWidths=[55 * mm, 30 * mm, 55 * mm, 30 * mm])
    ed_table.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("BACKGROUND", (0, 0), (-1, 0), GREEN_SOFT),
        ("TEXTCOLOR", (0, 0), (-1, 0), GREEN),
        ("LINEBELOW", (0, 0), (-1, 0), 0.75, GREEN),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("LINEABOVE", (0, -1), (-1, -1), 0.75, BORDER),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("ALIGN", (3, 0), (3, -1), "RIGHT"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
    ]))
    elements.append(ed_table)

    # ---- Net payable ----
    elements.append(Spacer(1, 10))

    net_rows = [
        ["Net Salary (before bonus)", f"Rs. {payroll.net_salary:,.2f}"],
        ["Net Payable", f"Rs. {payroll.final_payable:,.2f}"],
    ]
    net_table = Table(net_rows, colWidths=[110 * mm, 50 * mm])
    net_table.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("TEXTCOLOR", (0, 0), (-1, 0), INK_SOFT),
        ("TEXTCOLOR", (0, 1), (-1, 1), colors.white),
        ("BACKGROUND", (0, 1), (-1, 1), INK),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("LINEBELOW", (0, 0), (-1, 0), 0.5, BORDER),
    ]))
    elements.append(net_table)

    of_company = f" of {escape(company_name)}" if company_name else ""
    elements.append(Paragraph(
        f"This is a system-generated payslip{of_company}, computed from "
        "attendance and payroll records. No physical signature is required.",
        footer_style,
    ))
    elements.append(Paragraph(
        f"Generated with {escape(branding.PRODUCT_FULL_NAME)} &middot; "
        f"{escape(branding.CREDIT_LINE)} &middot; {escape(branding.website_label())}",
        footer_style,
    ))

    doc.build(elements)
    buffer.seek(0)
    return buffer


def get_employee_payroll(employee_obj, year, month):
    """Backwards-compatible wrapper - the formula lives in services/payroll.py."""
    from app.services.payroll import calculate_payroll

    return calculate_payroll(employee_obj, year, month)
