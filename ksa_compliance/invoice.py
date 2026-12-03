from dataclasses import dataclass
from enum import Enum
from typing import Literal, List
import frappe
from frappe import _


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
