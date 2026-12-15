from django import template

register = template.Library()


@register.simple_tag
def open_positions_count():
    """Number of openings that are Open right now (for the recruitment tab bar)."""
    from app.models import JobOpening

    return JobOpening.objects.filter(status=JobOpening.Status.OPEN).count()
