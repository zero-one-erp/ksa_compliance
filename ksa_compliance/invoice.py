import re
from dataclasses import dataclass
from enum import Enum
from typing import Literal, List
import frappe
from frappe import _
from frappe.utils import flt

from ksa_compliance import logger


class InvoiceMode(Enum):
    Auto = 'Let the system decide (both)'
    Simplified = 'Simplified Tax Invoices'
    Standard = 'Standard Tax Invoices'

    @staticmethod
    def from_literal(mode: str) -> 'InvoiceMode':
        for value in InvoiceMode:
            if value.value == mode:
                return value
        raise ValueError(f'Unknown value: {mode}')


InvoiceType = Literal['Standard', 'Simplified']


@dataclass
class InvoiceDiscountReason:
    name: str | None
    code: int | None


# The names are the values invoices store and the lookup matches, so they are never translated here: a list built
# with _() at import took the language of whichever request or job imported the module first, and under Arabic no
# stored name matched, so allowances went to ZATCA without their reason. Forms translate them for display.
ZATCA_DISCOUNT_REASONS = [
    InvoiceDiscountReason('Bonus for works ahead of schedule', 41),
    InvoiceDiscountReason('Other bonus', 42),
    InvoiceDiscountReason("Manufacturer's consumer discount", 60),
    InvoiceDiscountReason('Due to military status', 62),
    InvoiceDiscountReason('Due to work accident', 63),
    InvoiceDiscountReason('Special agreement', 64),
    InvoiceDiscountReason('Production error discount', 65),
    InvoiceDiscountReason('New outlet discount', 66),
    InvoiceDiscountReason('Sample discount', 67),
    InvoiceDiscountReason('End of range discount', 68),
    InvoiceDiscountReason('Incoterm discount', 70),
    InvoiceDiscountReason('Point of sales threshold allowance', 71),
    InvoiceDiscountReason('Material surcharge/deduction', 88),
    InvoiceDiscountReason('Discount', 95),
    InvoiceDiscountReason('Special rebate', 100),
    InvoiceDiscountReason('Fixed long term', 102),
    InvoiceDiscountReason('Temporary', 103),
    InvoiceDiscountReason('Standard', 104),
    InvoiceDiscountReason('Yearly turnover', 105),
]


@frappe.whitelist()
def get_zatca_invoice_discount_reason_list() -> List[str]:
    return [v.name for v in ZATCA_DISCOUNT_REASONS]


def get_zatca_discount_reason_by_name(name: str) -> InvoiceDiscountReason:
    found = next((v for v in ZATCA_DISCOUNT_REASONS if v.name == name), None)
    if found is None and name:
        # A name stored in the current language by a version that listed translated names.
        found = next((v for v in ZATCA_DISCOUNT_REASONS if _(v.name) == name), None)
    return found or InvoiceDiscountReason(None, None)


# The reason ZATCA's list gives an allowance nobody named (UNCL 5189 code 95).
DEFAULT_DISCOUNT_REASON = 'Discount'


def get_zatca_discount_reason_for_allowance(name: str | None, reference: str = '') -> InvoiceDiscountReason:
    """The reason an allowance is reported with: ``name`` when ZATCA lists it; otherwise "Discount" (95), and the
    unknown value is logged. An allowance never goes without a reason and its code (BR-33, BR-CO-21; on a line
    BR-42, BR-CO-23)."""
    if not name:
        return get_zatca_discount_reason_by_name(DEFAULT_DISCOUNT_REASON)
    found = get_zatca_discount_reason_by_name(name)
    if found.code is None:
        where = reference or 'an invoice'
        logger.warning(f'Unknown ZATCA discount reason {name!r} on {where}: reported as {DEFAULT_DISCOUNT_REASON}')
        found = get_zatca_discount_reason_by_name(DEFAULT_DISCOUNT_REASON)
    return found


# A tax row that says it is VAT, in its description or its account's name. Whole words: «Private delivery» holds «vat».
VAT_NAME = re.compile(r'(?<![a-z])vat(?![a-z])|value[ -]added|قيم[ةه]\s+(?:ال)?مضاف[ةه]', re.IGNORECASE)
TAX_WORD = re.compile(r'ضريب[ةه]')


def _vat_sign(row) -> int:
    """How surely a tax row is VAT: 3 it says so; 2 it says «ضريبة», has a rate or sits on a tax account; 1 nothing
    says so. On an income or expense account, which is a charge's own, 1 for either of the first two and else 0."""
    head = row.get('account_head')
    account_type = frappe.get_cached_value('Account', head, 'account_type') if head else None
    root_type = frappe.get_cached_value('Account', head, 'root_type') if head else None
    text = f'{row.get("description") or ""} {head or ""}'
    if VAT_NAME.search(text):
        sign = 3
    elif account_type == 'Tax' or flt(row.get('rate')) or TAX_WORD.search(text):
        sign = 2
    else:
        sign = 1
    is_charge_account = root_type in ('Income', 'Expense') and account_type != 'Tax'
    return min(sign, 2) - 1 if is_charge_account else sign


def charges_beside_vat(doc) -> float:
    """What the invoice's taxes and charges hold beside its VAT, in its own currency: a delivery or a service charge.

    ERPNext keeps every addition to a bill in one table and one total, so a sale with 11.25 of VAT and a delivery
    charge of 10.00 has a `total_taxes_and_charges` of 21.25. The VAT is the rows with the strongest sign of it on this
    invoice (`_vat_sign`), with any other row on their accounts; the rest are charges. zerone_print splits a paper's
    totals by the same rule (printing/view.py `split_taxes`): keep the two the same, so that the QR code and the paper
    it is printed on say one VAT.
    """
    rows = doc.get('taxes') or []
    signs = [_vat_sign(row) for row in rows]
    best = max(signs, default=0)
    accounts = {row.get('account_head') for row, sign in zip(rows, signs) if sign and sign == best}
    charges = 0.0
    for row in rows:
        if row.get('account_head') not in accounts:
            after = row.get('tax_amount_after_discount_amount')
            charges += flt(row.get('tax_amount') if after is None else after)
    return charges
