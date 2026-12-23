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
AT_ZERO = 3


def split(rows) -> tuple[list, list]:
    """(the VAT rows, the other charges). The VAT is the rows most surely so on this document (``sign``), the 0% row
    beside them, and any other row on their accounts. The rest are charges."""
    signs = [sign(row) for row in rows]
    best = max(signs, default=0)
    accounts = {row.get('account_head') for row, found in zip(rows, signs) if found and found in (best, AT_ZERO)}
    vat = [row for row in rows if row.get('account_head') in accounts]
    return vat, [row for row in rows if row.get('account_head') not in accounts]


def sign(row) -> int:
    """How surely a row is the VAT:

    6: it names the tax at its rate: «VAT 15%», «ضريبة 15%», or VAT at the rate an item's own template gives;
    5: it says VAT with an amount alone, or has the VAT's rate and no name for it;
    4: it says «ضريبة» with an amount alone; or it says VAT on a charge's own account (an income or expense account),
       where a delivery that «includes VAT» says so too;
    3: it names the tax at 0% and takes nothing: the VAT of an exempt sale, unless a row above takes some;
    2: it says «ضريبة» at another rate or on a charge's own account, or only its account says so: a tax account;
    1: nothing says so;
    0: nothing says so, and it is on a charge's own account.
    """
    head = row.get('account_head')
    account_type = frappe.get_cached_value('Account', head, 'account_type') if head else None
    root_type = frappe.get_cached_value('Account', head, 'root_type') if head else None
    says_vat, says_tax = SAYS_VAT.search(_words(row)), SAYS_TAX.search(_words(row))
    by_rate = _by_rate(row)
    rate = flt(row.get('rate')) if by_rate else 0
    # A row that an item's template added keeps a rate of 0 here: the rate is on the item
    by_items = by_rate and not rate and bool(flt(row.get('tax_amount')))
    if root_type in ('Income', 'Expense') and account_type != 'Tax':
        return 4 if says_vat or (says_tax and rate == VAT_RATE) else 2 if says_tax else 0
    if by_rate and not rate and not by_items and (says_vat or says_tax):
        return AT_ZERO
    if (says_vat and by_rate) or (says_tax and rate == VAT_RATE):
        return 6
    if says_vat or rate == VAT_RATE or by_items:
        return 5
    if says_tax and not by_rate:
        return 4
    return 2 if says_tax or account_type == 'Tax' else 1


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
