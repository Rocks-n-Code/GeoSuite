"""API well numbers.

Raster and well files write the same API in many ways: ``15-159-00002``,
``15159000020000``, ``15-159-00002-0001``, ``1515900002``. Wells are matched on
the first 10 digits (state, county, unique well number); the sidetrack /
event suffix (digits 11-14) is kept for display only.
"""
from __future__ import annotations

import re

_API_RE = re.compile(r"(?<!\d)(\d{2})[-_ ]?(\d{3})[-_ ]?(\d{5})(?:[-_ ]?(\d{2})(?:[-_ ]?(\d{2}))?)?(?!\d)")


def digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def api10(s) -> str:
    """The 10-digit well key of an API string, '' when it doesn't look like one.

    A plain number with fewer digits (some tables drop the leading zero of the
    state code, e.g. 5001...) is left-padded to 10 digits.
    """
    if s is None:
        return ""
    if isinstance(s, float):
        if s != s:              # NaN
            return ""
        s = f"{s:.0f}"
    d = digits(s)
    if len(d) >= 10:
        return d[:10]
    if 8 <= len(d) < 10:
        return d.zfill(10)
    return ""


def api_from_name(name: str) -> str:
    """The API in a file name such as '15-159-00002-0001_355660.tif', with its
    dashes, or '' when none is found."""
    m = _API_RE.search(name or "")
    if not m:
        return ""
    parts = [p for p in m.groups() if p]
    return "-".join(parts)


def pretty(s) -> str:
    """'1515900002' -> '15-159-00002'."""
    d = api10(s)
    return f"{d[:2]}-{d[2:5]}-{d[5:10]}" if d else str(s or "")
