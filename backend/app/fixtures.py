"""Synthetic demo data — vendors, purchase orders, and pre-seeded invoice history.

All companies, GSTINs and bank accounts are fictional. Plaintext bank
accounts exist only here (to print them on generated test PDFs); the
database stores only their HMAC + last 4 digits.

The history is designed around the four headline edge cases:
  1. Split billing overrun  -> PO-2026-0102 already has 2 approved invoices
  2. Disguised duplicate    -> INV-0042 from Shree Ganesh already approved
  3. Bank details changed   -> Kaveri Logistics' real account is on file
  4. Prompt injection       -> any vendor; caught at the document level
"""
from datetime import date

from .crypto import gstin_check_char


def _gstin(state: str, pan: str, entity: str = "1") -> str:
    first14 = f"{state}{pan}{entity}Z"
    return first14 + gstin_check_char(first14)


VENDORS = [
    {
        "code": "V-001", "name": "Shree Ganesh Office Supplies Pvt Ltd",
        "aliases": ["Shree Ganesh Office Supplies", "SGOS", "Shree Ganesh Stationers"],
        "gstin": _gstin("27", "AAKCS4821K"),            # Maharashtra
        "bank_account": "50200041827731", "bank_ifsc": "HDFC0000123",
        "address": "14 Kalbadevi Road, Mumbai 400002", "status": "approved",
    },
    {
        "code": "V-002", "name": "Nimbus Cloud Services LLP",
        "aliases": ["Nimbus Cloud", "Nimbus Cloud Services"],
        "gstin": _gstin("29", "AAJFN7310M"),            # Karnataka
        "bank_account": "917020058846132", "bank_ifsc": "UTIB0000456",
        "address": "3rd Floor, 80 Feet Road, Koramangala, Bengaluru 560034", "status": "approved",
    },
    {
        "code": "V-003", "name": "Patel Industrial Components",
        "aliases": ["Patel Industrial", "PIC"],
        "gstin": _gstin("24", "ABZPP6612D"),            # Gujarat
        "bank_account": "38461902275", "bank_ifsc": "SBIN0002741",
        "address": "Plot 22, GIDC Vatva, Ahmedabad 382445", "status": "approved",
    },
    {
        "code": "V-004", "name": "Kaveri Logistics & Freight Pvt Ltd",
        "aliases": ["Kaveri Logistics", "Kaveri Freight"],
        "gstin": _gstin("33", "AADCK9054R"),            # Tamil Nadu
        "bank_account": "6012457788901", "bank_ifsc": "ICIC0006012",
        "address": "No. 9, Harbour Link Road, Chennai 600001", "status": "approved",
    },
    {
        "code": "V-005", "name": "Apex Trading Co",
        "aliases": ["Apex Trading"],
        "gstin": _gstin("07", "AAHFA3318Q"),            # Delhi
        "bank_account": "120004471236", "bank_ifsc": "PUNB0120000",
        "address": "B-41 Naraina Industrial Area, New Delhi 110028", "status": "blocked",
    },
]

# Fraudster's account used in the "bank details changed" edge case.
FRAUD_BANK_ACCOUNT = "40118822001934"
FRAUD_BANK_IFSC = "KKBK0000958"

# Line amounts are pre-tax; totals include 18% GST.
PURCHASE_ORDERS = [
    {
        "po_number": "PO-2026-0101", "vendor": "V-001", "issued_on": date(2026, 10, 6),
        "lines": [("A4 copier paper, 75 GSM (ream)", 200, 260.00),
                  ("Toner cartridge, HP 107A compatible", 20, 3400.00)],
    },
    {
        "po_number": "PO-2026-0102", "vendor": "V-002", "issued_on": date(2026, 7, 1),
        "lines": [("Managed cloud hosting (per month)", 12, 15000.00)],
    },
    {
        "po_number": "PO-2026-0103", "vendor": "V-003", "issued_on": date(2026, 10, 20),
        "lines": [("Deep groove ball bearing 6204-2RS", 400, 185.00),
                  ("Hex bolt M12 x 60, grade 8.8 (box of 50)", 30, 1240.00)],
    },
    {
        "po_number": "PO-2026-0104", "vendor": "V-004", "issued_on": date(2026, 11, 3),
        "lines": [("FTL freight Chennai to Pune (32 ft container)", 4, 46500.00)],
    },
    {
        "po_number": "PO-2026-0105", "vendor": "V-003", "issued_on": date(2026, 11, 10),
        "lines": [("Pillow block bearing UCP 205", 120, 640.00),
                  ("Shaft collar 25 mm", 200, 95.00)],
    },
    {
        "po_number": "PO-2026-0106", "vendor": "V-001", "issued_on": date(2026, 11, 12),
        "lines": [("Whiteboard marker, assorted (box of 10)", 60, 420.00),
                  ("Spiral notebook A5, 200 pages", 300, 85.00)],
    },
]

GST_RATE = 0.18


def po_total(po: dict) -> float:
    sub = sum(q * p for _, q, p in po["lines"])
    return round(sub * (1 + GST_RATE), 2)


# Already-approved invoices that exist when the demo starts.
SEED_INVOICES = [
    {   # Split billing history: months 1-4 and 5-8 of the hosting PO
        "vendor": "V-002", "po_number": "PO-2026-0102", "invoice_number": "NCS/26-27/0031",
        "invoice_date": date(2026, 8, 1),
        "lines": [("Managed cloud hosting, Jul-Oct 2026 (4 months)", 4, 15000.00)],
    },
    {
        "vendor": "V-002", "po_number": "PO-2026-0102", "invoice_number": "NCS/26-27/0058",
        "invoice_date": date(2026, 11, 1),
        "lines": [("Managed cloud hosting, Nov 2026-Feb 2027 (4 months)", 4, 15000.00)],
    },
    {   # Original of the disguised duplicate
        "vendor": "V-001", "po_number": "PO-2026-0101", "invoice_number": "INV-0042",
        "invoice_date": date(2026, 11, 18),
        "lines": [("A4 copier paper, 75 GSM (ream)", 100, 260.00),
                  ("Toner cartridge, HP 107A compatible", 10, 3400.00)],
    },
]
