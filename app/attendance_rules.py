from datetime import datetime, timedelta


def time_to_minutes(value):
    return value.hour * 60 + value.minute


def duration_to_minutes(duration):
    if not duration:
        return 0

    return int(duration.total_seconds() // 60)


def calculate_work_duration(in_time, out_time):
    if not in_time or not out_time:
        return timedelta(0)

    start = datetime.combine(datetime.today(), in_time)
    end = datetime.combine(datetime.today(), out_time)

    # Supports overnight shifts
    if end < start:
        end += timedelta(days=1)

    return end - start


def calculate_daily_overtime(attendance):
    rule = attendance.employee.shift_rule

    if not rule or rule.overtime_type not in {
        "DAILY",
        "BOTH",
    }:
        return timedelta(0)

    work_minutes = duration_to_minutes(attendance.work_duration)
    required_minutes = int(float(rule.required_hours) * 60)

    overtime_minutes = work_minutes - required_minutes
    overtime_minutes -= rule.daily_overtime_after_minutes

    if overtime_minutes <= 0:
        return timedelta(0)

    if rule.maximum_overtime_minutes_per_day:
        overtime_minutes = min(
            overtime_minutes,
            rule.maximum_overtime_minutes_per_day,
        )

    return timedelta(minutes=overtime_minutes)


def is_employee_weekly_off(employee, attendance_date):
    special_off = employee.weekly_off_dates.filter(
        off_date=attendance_date
    ).exists()

    if special_off:
        return True

    rule = employee.shift_rule

    if not rule or not rule.weekly_off_is_fixed:
        return False

    return attendance_date.weekday() == rule.weekly_off_day