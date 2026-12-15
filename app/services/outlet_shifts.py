"""
Outlet shifts as Shift Rules (Django Admin -> Shift rules -> "Used at outlets").

Shift rules are shared by time: one rule per distinct timing, linked to every
outlet that uses it - e.g.

    Opening 08:00-18:00  -> Branch A, Branch C, Branch D ...
    Middle  10:00-20:00  -> all outlets
    Closing 13:00-23:00  -> Branch A, Branch B ...

Automatic rules (code OUT-OPEN-..., OUT-MID-..., OUT-CLOSE-...) are made from
each outlet's opening / closing time:
    Opening = opening time -> + shift hours
    Middle  = Policy Settings default middle shift
    Closing = closing time - shift hours -> closing time
HR can edit any rule (time, grace ...) or link outlets to other rules.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

KINDS = {
    "OPEN": "Opening",
    "MID": "Middle",
    "CLOSE": "Closing",
}


def _add(t, minutes):
    if t is None:
        return None
    return (datetime.combine(date(2000, 1, 2), t) + timedelta(minutes=minutes)).time()


def automatic_times(location, policy):
    """{kind: (start, end)} for one outlet (missing times are left out)."""
    minutes = int(Decimal(policy.ops_shift_hours or 0) * 60)
    times = {}
    if location.opening_time:
        times["OPEN"] = (location.opening_time, _add(location.opening_time, minutes))
    if policy.ops_middle_shift_start and policy.ops_middle_shift_end:
        times["MID"] = (policy.ops_middle_shift_start, policy.ops_middle_shift_end)
    if location.closing_time:
        times["CLOSE"] = (_add(location.closing_time, -minutes), location.closing_time)
    return times


def rule_code(kind, start, end):
    return f"OUT-{kind}-{start:%H%M}-{end:%H%M}"


def get_or_create_rule(kind, start, end, policy):
    from app.models import ShiftRule

    rule = (
        ShiftRule.objects.filter(code__startswith=f"OUT-{kind}-", shift_start=start, shift_end=end)
        .order_by("id").first()
    )
    if rule is None:
        code = rule_code(kind, start, end)
        n = 2
        while ShiftRule.objects.filter(code=code).exists():
            code = f"{rule_code(kind, start, end)}-{n}"
            n += 1
        rule = ShiftRule.objects.create(
            code=code,
            name=f"{KINDS[kind]} {start:%H:%M}-{end:%H:%M}",
            shift_start=start,
            shift_end=end,
            required_hours=policy.ops_shift_hours or 8,
            concession_minutes=policy.ops_grace_minutes,
            weekly_off_is_fixed=False,
        )
    return rule


def link_automatic_rules(location, policy, kinds=("OPEN", "MID", "CLOSE")):
    """
    Link the outlet to the automatic rules for its times. For each kind,
    automatic rules of that kind it was linked to before are replaced;
    rules HR made / linked by hand are kept. Returns the linked rules.
    """
    if location.location_type != "OUTLET":
        return []
    times = automatic_times(location, policy)
    linked = []
    for kind in kinds:
        old = location.outlet_shift_rules.filter(code__startswith=f"OUT-{kind}-")
        if kind not in times:
            continue
        rule = get_or_create_rule(kind, *times[kind], policy)
        for previous in old.exclude(pk=rule.pk):
            previous.outlets.remove(location)
        rule.outlets.add(location)
        linked.append(rule)
    return linked


def relink_after_change(locations, policy, policy_changed=()):
    """
    Called after Policy Settings is saved.
      * outlet opening time changed  -> its Opening rule follows
      * outlet closing time changed  -> its Closing rule follows
      * outlet has no rules yet      -> all three are linked
      * shift hours changed          -> Opening + Closing for every outlet
      * default middle shift changed -> Middle for every outlet
    """
    changed_count = 0
    for location, changed_fields in locations:
        if location.location_type != "OUTLET":
            continue
        kinds = set()
        if not location.outlet_shift_rules.exists():
            kinds = {"OPEN", "MID", "CLOSE"}
        if "opening_time" in changed_fields or "ops_shift_hours" in policy_changed:
            kinds.add("OPEN")
        if "closing_time" in changed_fields or "ops_shift_hours" in policy_changed:
            kinds.add("CLOSE")
        if {"ops_middle_shift_start", "ops_middle_shift_end"} & set(policy_changed):
            kinds.add("MID")
        if kinds and (location.opening_time or location.closing_time):
            link_automatic_rules(location, policy, kinds=[k for k in ("OPEN", "MID", "CLOSE") if k in kinds])
            changed_count += 1
    return changed_count
