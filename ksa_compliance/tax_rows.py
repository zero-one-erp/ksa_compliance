"""Which rows of a sale's taxes table are its VAT, and which are other charges: a delivery, a service charge, a fee.

ERPNext keeps them in one table and adds them up into one total, so whatever states that total as the VAT says 21.25 for
11.25 of VAT and a delivery charge of 10.00.

This file is the same to the byte in ksa_compliance (tax_rows.py: the VAT in the Phase 1 QR code) and in zerone_print
(printing/tax_rows.py: the VAT on the paper), so that a paper and its QR code say one VAT. Change both in one round.
"""

import re

import frappe
from frappe.utils import flt

# What a row says it is, in its description or its account's name. VAT is a word of its own, or stands in capitals inside
# one («InputVAT»): «Private delivery» and «Renovation» hold «vat».
SAYS_VAT = re.compile(
    r'(?<![A-Z])VAT|(?i:(?<![a-z])vat(?![a-z])|value[ -]added)'
    r'|قيم[ةه]\s+(?:ال)?مضاف[ةه]|(?<!\w)ض[\s.]+ق[\s.]+م(?!\w)'
)
SAYS_TAX = re.compile(r'ضريب[ةه]|ضرائب|(?i:(?<![a-z])tax(?:es)?(?![a-z]))')
# Saudi Arabia's VAT, in percent. A row at another rate is the VAT by its words alone.
VAT_RATE = 15
AT_ZERO = 'a tax at 0%'
# How surely a row is the VAT, by what it says and by its account: (a tax account, where ERPNext's own form looks for a tax;
# another balance-sheet account; an income or expense account). A charge is kept on the last two, and often speaks of VAT
# itself: «رسوم توصيل شاملة ضريبة القيمة المضافة», «محتجز 10% قبل ضريبة القيمة المضافة». 0 is never the VAT.
SIGNS = {
    'VAT at its rate': (11, 10, 9),  # «VAT 15%», or VAT at the rate its items' own templates give
    'tax at its rate': (11, 9, 3),  # «ضريبة 15%»
    'VAT at another rate': (11, 3, 3),  # «VAT 5%»
    'the rate, no name': (10, 7, 0),
    'VAT, an amount': (11, 5, 3),  # «ضريبة القيمة المضافة» as a web shop's order brings it
    'tax, an amount': (8, 4, 2),  # «ضريبة»
    "the items' rates, no name": (6, 5, 0),
    AT_ZERO: (6, 4, 4),  # the VAT of an exempt sale, unless a row above takes some
    'tax at another rate': (2, 2, 2),  # «ضريبة البلدية 5%»
    'no name': (2, 1, 0),
}


def split(rows) -> tuple[list, list]:
    """(the VAT rows, the other charges). The VAT is the rows most surely so on this document (``sign``), the 0% row
    beside them, and any other row on their accounts. The rest are charges."""
    signs = [sign(row) for row in rows]
    best = max(signs, default=0)
    accounts = {
        row.get('account_head') for row, found in zip(rows, signs) if found and (found == best or says(row) == AT_ZERO)
    }
    vat = [row for row in rows if row.get('account_head') in accounts]
    return vat, [row for row in rows if row.get('account_head') not in accounts]


def sign(row) -> int:
    """How surely a row is the VAT (``SIGNS``): the larger, the surer."""
    head = row.get('account_head')
    account_type = frappe.get_cached_value('Account', head, 'account_type') if head else None
    root_type = frappe.get_cached_value('Account', head, 'root_type') if head else None
    return SIGNS[says(row)][0 if account_type == 'Tax' else 2 if root_type in ('Income', 'Expense') else 1]


def says(row) -> str:
    """What a row says it is: by its words, and by its rate or its amount alone."""
    name = 'VAT' if SAYS_VAT.search(_words(row)) else 'tax' if SAYS_TAX.search(_words(row)) else ''
    by_rate, rate = _by_rate(row), flt(row.get('rate'))
    if not by_rate:
        return f'{name}, an amount' if name else 'no name'
    if rate == VAT_RATE:
        return f'{name} at its rate' if name else 'the rate, no name'
    if rate:
        # A rate below nothing is no VAT: it is a retention that speaks of it
        return 'VAT at another rate' if name == 'VAT' and rate > 0 else 'tax at another rate' if name else 'no name'
    if flt(row.get('tax_amount')):
        # A row that an item's template added keeps a rate of 0 here: the rate is on the item
        return 'VAT at its rate' if name == 'VAT' else 'tax, an amount' if name else "the items' rates, no name"
    return AT_ZERO if name else 'no name'


def has_a_vat_rate(row) -> bool:
    """Whether a VAT row is known by more than the word «ضريبة» or its account: it says VAT, or it is at the VAT's rate,
    at its items' own or at 0%. Only such a row's rate, and its share of each line, are the VAT's to print."""
    return bool(SAYS_VAT.search(_words(row))) or (_by_rate(row) and flt(row.get('rate')) in (0, VAT_RATE))


def amount(row) -> float:
    """What a row adds to the bill: after the discount, also when that took the whole bill (0 is an amount, not missing)."""
    after = row.get('tax_amount_after_discount_amount')
    return flt(row.get('tax_amount') if after is None else after)


def _words(row) -> str:
    return ' '.join(str(row.get(field) or '') for field in ('description', 'account_head'))


def _by_rate(row) -> bool:
    return row.get('charge_type') not in ('Actual', 'On Item Quantity')
