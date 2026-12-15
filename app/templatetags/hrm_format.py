from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def inr(value, decimals=0):
    """12345678.5 -> '1,23,45,679' (Indian digit grouping)."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return value
    decimals = int(decimals or 0)
    text = f"{abs(number):.{decimals}f}"
    whole, _, frac = text.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    result = whole + (f".{frac}" if frac else "")
    return f"-{result}" if number < 0 else result


@register.filter
def initials(name):
    """'Bablu Kumar Jha' -> 'BJ'."""
    parts = [p for p in str(name or "").replace("/", " ").split() if p[:1].isalnum()]
    if not parts:
        return "?"
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


@register.filter
def avatar_tone(value):
    """Stable colour number 0-5 for an avatar, from the name or id."""
    return sum(ord(ch) for ch in str(value or "")) % 6


@register.filter
def tenure(start, end=None):
    """Length of service: '2y 3m', '5m', 'New' (under a month)."""
    from datetime import date

    if not start:
        return ""
    end = end or date.today()
    months = (end.year - start.year) * 12 + (end.month - start.month) - (1 if end.day < start.day else 0)
    if months < 1:
        return "New"
    years, months = divmod(months, 12)
    if years and months:
        return f"{years}y {months}m"
    return f"{years}y" if years else f"{months}m"
