"""Shared number formatting. Missing data is always shown as 'n/a', never as zero."""
import math


def missing(x) -> bool:
    return x is None or (isinstance(x, float) and not math.isfinite(x))


def money(x) -> str:
    if missing(x):
        return "n/a"
    sign, v = ("-" if x < 0 else ""), abs(float(x))
    for size, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= size:
            return f"{sign}${v / size:,.1f}{suffix}"
    return f"{sign}${v:,.0f}"


def price(x) -> str:
    if missing(x):
        return "n/a"
    return f"-${abs(x):,.2f}" if x < 0 else f"${x:,.2f}"


def pct(x) -> str:
    return "n/a" if missing(x) else f"{x * 100:.1f}%"


def multiple(x) -> str:
    return "n/a" if missing(x) else f"{x:,.1f}x"


def count(x) -> str:
    return "n/a" if missing(x) else f"{x / 1e6:,.1f}M"
