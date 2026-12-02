"""Small security helpers: bank-account HMAC and GSTIN validation."""
import hashlib
import hmac
import re

from .config import get_settings

_GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def normalize_account(account: str) -> str:
    """Keep digits only, so '0123 4567-89' and '0123456789' compare equal."""
    return re.sub(r"\D", "", account or "")


def bank_hmac(account: str) -> str:
    """HMAC-SHA256 of the account number.

    We store this instead of the number. Two invoices with the same account
    produce the same HMAC, so we can compare without ever keeping the
    plaintext. Unlike a plain hash, an attacker with a DB dump can't
    brute-force short account numbers without also stealing the key.
    """
    key = get_settings().bank_hmac_key.encode()
    return hmac.new(key, normalize_account(account).encode(), hashlib.sha256).hexdigest()


def last4(account: str) -> str:
    digits = normalize_account(account)
    return digits[-4:] if len(digits) >= 4 else digits


def gstin_check_char(first14: str) -> str:
    """GSTIN checksum (Luhn mod-36 variant used by the GST network)."""
    total = 0
    for i, ch in enumerate(first14):
        product = _GSTIN_CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return _GSTIN_CHARS[(36 - total % 36) % 36]


def is_valid_gstin(gstin: str | None) -> bool:
    if not gstin:
        return False
    g = gstin.strip().upper()
    return bool(GSTIN_RE.match(g)) and gstin_check_char(g[:14]) == g[14]
