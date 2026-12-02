"""Normalization helpers shared by the pipeline and the seed data."""
import re


def norm_invoice_number(n: str | None) -> str | None:
    """'INV-0042', 'inv 42', 'INV/0042' -> 'INV42'.

    Uppercase, drop separators, and strip leading zeros from each digit run,
    so cosmetic reformatting can't be used to slip a duplicate through.
    """
    if not n:
        return None
    s = re.sub(r"[^A-Z0-9]", "", n.upper())
    s = re.sub(r"\d+", lambda m: str(int(m.group())), s)
    return s or None
