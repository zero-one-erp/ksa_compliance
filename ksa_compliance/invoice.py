from dataclasses import dataclass
from enum import Enum
from typing import Literal, List
import frappe
from frappe import _

from ksa_compliance import logger, tax_rows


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


def charges_beside_vat(doc) -> float:
    """What the invoice's taxes and charges hold beside its VAT, in its own currency: a delivery, a service charge, a fee.

    ERPNext adds them all up into `total_taxes_and_charges`. zerone_print splits a paper's totals by the same rule
    (`tax_rows`), so that the QR code and the paper it is printed on say one VAT.
    """
    return sum(tax_rows.amount(row) for row in tax_rows.split(doc.get('taxes') or [])[1])


def charges_beside_vat_by_invoice(filters, doctype: str = 'Sales Invoice', base: bool = False) -> dict[str, float]:
    """``charges_beside_vat`` of each invoice that ``filters`` finds, by its name: what a report or a shift takes off the
    `total_taxes_and_charges` it adds up. An invoice that holds no charge is not in it. ``base``: in the company's
    currency. No permission is checked here: the caller adds up the invoices it may read.
    """
    table, prefix = 'Sales Taxes and Charges', 'base_' if base else ''
    # A row alone on an account typed Tax is the VAT whatever it says (`tax_rows.split`), so those invoices are not read
    typed_tax = frappe.get_all('Account', filters={'account_type': 'Tax'}, pluck='name')
    names = frappe.get_all(
        doctype,
        filters=filters,
        or_filters=[[table, 'idx', '>', 1], [table, 'account_head', 'not in', typed_tax]],
        pluck='name',
        distinct=True,
    )
    if not names:
        return {}
    sales = {}
    for row in frappe.get_all(
        table,
        filters={'parenttype': doctype, 'parent': ['in', names]},
        fields=[
            'parent',
            'charge_type',
            'description',
            'account_head',
            'rate',
            f'{prefix}tax_amount as tax_amount',
            f'{prefix}tax_amount_after_discount_amount as tax_amount_after_discount_amount',
        ],
        order_by='',
    ):
        sales.setdefault(row.parent, []).append(row)
    charges, told = {}, {}
    for name, rows in sales.items():
        # The rule reads a row's words, account and rate, and of its amount only whether there is one. A shop's sales carry
        # the rows of a few templates, so it is asked once for each kind of sale: a busy month is thousands of them.
        kind = tuple((row.charge_type, row.description, row.account_head, row.rate, not row.tax_amount) for row in rows)
        if kind not in told:
            beside = tax_rows.split(rows)[1]
            told[kind] = [any(row is charge for charge in beside) for row in rows]
        amount = sum(tax_rows.amount(row) for row, is_charge in zip(rows, told[kind]) if is_charge)
        if amount:
            charges[name] = amount
    return charges
