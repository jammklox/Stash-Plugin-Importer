"""Site extractors for erome.com and nudostar.tv."""

from .base import SiteError  # noqa: F401
from . import erome, nudostar  # noqa: F401


def detect(value):
    """Return (site, parsed) for a URL or None."""
    parsed = erome.parse_url(value)
    if parsed:
        return "erome", parsed
    parsed = nudostar.parse_url(value)
    if parsed:
        return "nudostar", parsed
    return None
