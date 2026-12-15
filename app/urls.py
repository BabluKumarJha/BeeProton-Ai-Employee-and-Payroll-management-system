from django.urls import path

from app import views, views_advance as adv, views_biometric as bio, views_bonus as bonus, views_holiday as hol
from app import views_recruitment as rec
from app import views_openings as job
from app import views_wfh as wfh

app_name = "app"

urlpatterns = [
    # HR panel
    path("", views.dashboard, name="home"),
    path("dashboard/", views.dashboard, name="dashboard"),

    path("employees/", views.employee_list, name="employee_list"),
    path("employees/add/", views.employee_create, name="employee_create"),
    path("employees/filters/", views.employee_filters, name="employee_filters"),
    path("employees/filters/export/", views.employee_filters_export, name="employee_filters_export"),
    path("employees/import/", views.employee_import, name="employee_import"),
    path("employees/<int:pk>/", views.employee_profile, name="employee_profile"),
    path("employees/<int:pk>/edit/", views.employee_edit, name="employee_edit"),
    path("employees/<int:pk>/enable/", views.employee_enable, name="employee_enable"),
    path("employees/<int:pk>/disable/", views.employee_disable, name="employee_disable"),
    path("employees/<int:pk>/reset-password/", views.employee_reset_password, name="employee_reset_password"),
    path("employees/<int:pk>/salary-slip/", views.salary_slip_download, name="salary_slip_download"),

    path("attendance/", views.attendance_list, name="attendance_list"),
    path("attendance/import/", views.attendance_import, name="attendance_import"),
    path("attendance/<int:pk>/edit/", views.attendance_edit, name="attendance_edit"),

    path("leaves/", views.leave_list, name="leave_list"),
    path("leaves/<int:pk>/approve/", views.leave_approve, name="leave_approve"),
    path("leaves/<int:pk>/reject/", views.leave_reject, name="leave_reject"),

    # Work from home (head office staff only)
    path("work-from-home/", wfh.wfh_list, name="wfh_list"),
    path("work-from-home/<int:pk>/approve/", wfh.wfh_approve, name="wfh_approve"),
    path("work-from-home/<int:pk>/reject/", wfh.wfh_reject, name="wfh_reject"),
    path("work-from-home/log/export/", wfh.wfh_log_export, name="wfh_log_export"),

    path("payroll/", views.payroll, name="payroll"),
    path("payroll_list", views.payroll, name="payroll_list"),
    path("payroll/generate/", views.payroll_generate, name="payroll_generate"),
    path("payroll/<int:pk>/mark-paid/", views.payroll_mark_paid, name="payroll_mark_paid"),
    path("payroll/<int:pk>/mark-unpaid/", views.payroll_mark_unpaid, name="payroll_mark_unpaid"),
    path("payroll/mark-paid/", views.payroll_mark_paid_bulk, name="payroll_mark_paid_bulk"),
    path("payroll/email-slips/", views.payroll_email_slips, name="payroll_email_slips"),
    path("advances/", adv.advance_list, name="advance_list"),
    path("advances/<int:pk>/toggle/", adv.advance_toggle, name="advance_toggle"),
    path("bonus-forecast/", bonus.bonus_forecast, name="bonus_forecast"),
    path("bonus-forecast/export/", bonus.bonus_forecast_export, name="bonus_forecast_export"),

    path("hr-rules/", views.hr_rules, name="hr_rules"),
    path("hr-rules/apply/", views.hr_rules_apply, name="hr_rules_apply"),
    path("hr-rules/reset/", views.hr_rules_reset, name="hr_rules_reset"),

    # Holiday calendar
    path("holidays/", hol.holiday_list, name="holiday_list"),
    path("holidays/add/", hol.holiday_add, name="holiday_add"),
    path("holidays/import/", hol.holiday_import, name="holiday_import"),
    path("holidays/template/", hol.holiday_template, name="holiday_template"),
    path("holidays/export/", hol.holiday_export, name="holiday_export"),
    path("holidays/delete-selected/", hol.holiday_bulk_delete, name="holiday_bulk_delete"),
    path("holidays/<int:pk>/edit/", hol.holiday_edit, name="holiday_edit"),
    path("holidays/<int:pk>/delete/", hol.holiday_delete, name="holiday_delete"),

    # Recruitment tracker
    path("recruitment/", rec.recruitment_list, name="recruitment_list"),
    path("recruitment/export/", rec.recruitment_export, name="recruitment_export"),
    path("recruitment/add/", rec.candidate_add, name="candidate_add"),
    path("recruitment/<int:pk>/", rec.candidate_detail, name="candidate_detail"),
    path("recruitment/<int:pk>/edit/", rec.candidate_edit, name="candidate_edit"),
    path("recruitment/<int:pk>/delete/", rec.candidate_delete, name="candidate_delete"),
    path("recruitment/openings/", job.opening_list, name="opening_list"),
    path("recruitment/openings/export/", job.opening_export, name="opening_export"),
    path("recruitment/openings/add/", job.opening_add, name="opening_add"),
    path("recruitment/openings/<int:pk>/", job.opening_detail, name="opening_detail"),
    path("recruitment/openings/<int:pk>/edit/", job.opening_edit, name="opening_edit"),
    path("recruitment/openings/<int:pk>/close/", job.opening_close, name="opening_close"),
    path("recruitment/openings/<int:pk>/reopen/", job.opening_reopen, name="opening_reopen"),
    path("recruitment/openings/<int:pk>/delete/", job.opening_delete, name="opening_delete"),
    path("recruitment/agencies/", rec.agency_list, name="agency_list"),
    path("recruitment/agencies/add/", rec.agency_add, name="agency_add"),
    path("recruitment/agencies/<int:pk>/edit/", rec.agency_edit, name="agency_edit"),
    path("recruitment/agencies/<int:pk>/delete/", rec.agency_delete, name="agency_delete"),

    # Biometric integration (HR pages)
    path("biometric/", bio.biometric_home, name="biometric"),
    path("biometric/test/", bio.biometric_test, name="biometric_test"),
    path("biometric/sync/", bio.biometric_sync, name="biometric_sync"),
    path("biometric/rebuild/", bio.biometric_rebuild, name="biometric_rebuild"),
    path("biometric/devices/add/", bio.biometric_device_save, name="biometric_device_add"),
    path("biometric/devices/<int:pk>/", bio.biometric_device_save, name="biometric_device_edit"),
    path("biometric/devices/<int:pk>/toggle/", bio.biometric_device_toggle, name="biometric_device_toggle"),

    # eSSL / ZKTeco device push (ADMS) - devices call these directly
    path("iclock/cdata", bio.adms_cdata, name="adms_cdata"),
    path("iclock/cdata.aspx", bio.adms_cdata),
    path("iclock/getrequest", bio.adms_getrequest, name="adms_getrequest"),
    path("iclock/getrequest.aspx", bio.adms_getrequest),
    path("iclock/devicecmd", bio.adms_devicecmd, name="adms_devicecmd"),

    # BeeProton PeopleDesk REST API (X-API-Key)
    path("api/v1/punches/", bio.api_punches, name="api_punches"),
    path("api/v1/attendance/", bio.api_attendance, name="api_attendance"),

    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),

    # Employee portal
    path("employee/login/", views.employee_login, name="employee_login"),
    path("employee/logout/", views.employee_logout, name="employee_logout"),
    path("employee/dashboard/", views.employee_self_dashboard, name="employee_self_dashboard"),
    path("employee/dashboard/", views.employee_self_dashboard, name="employee_dashboard"),
    path("employee/salary-slip/", views.employee_salary_slip, name="employee_salary_slip"),
    path("employee/wfh/punch-in/", wfh.wfh_punch_in, name="wfh_punch_in"),
    path("employee/wfh/punch-out/", wfh.wfh_punch_out, name="wfh_punch_out"),
    path("employee/wfh/punch-in-again/", wfh.wfh_punch_again, name="wfh_punch_again"),
    path("employee/wfh/note/", wfh.wfh_portal_note, name="wfh_portal_note"),
]
