"""Which ZATCA unit (ZATCA Business Settings) signs an invoice (ZerOne R-07 c, K1, 13 Dec 2026).

Each unit keeps its own invoice counter (ICV) and previous-invoice hash (PIH). Until now every step found the unit by
the invoice's company alone. From here the unit an invoice is signed with is stored on its additional fields
(`business_settings`) when they are made, and every later step (send, resend, fix rejection, print, PDF/A-3) reads
it back from there, so a later change of the company's units or of a till's unit never moves a signed invoice.

`chosen_unit` answers, in order:
  1. an invoice already prepared: the unit stored on it, while that unit is Active; a stored unit no longer Active
     (revoked), or none stored (prepared before K1), gives None: the company's unit, as before, never a hook's;
  2. a credit note: the unit that signed its original invoice, while Active (Dot, 13 Dec 2026: a return is signed
     by its original's unit until ZATCA's sandbox shows a note may be signed by another unit); an original prepared
     with no unit stored, or by one revoked since, gives None (the company's unit);
  3. another app's choice, through the `zatca_unit_for_invoice` hook (zerone_business binds a till to a unit): each
     entry is a dotted path to `fn(invoice) -> unit name | None`, the last app's answer that is not empty wins, and an
     answer that is not an Active unit of the invoice's company is refused, never replaced by a guess;
  4. None: the caller takes the company's first unit (ZATCABusinessSettings.for_company: its oldest Active unit, the
     only one when it has one). A second unit (K2) signs only what steps 1-3 give it.
With one unit per company and no hook, every answer is that unit: behaviour is unchanged.
"""

from typing import Optional

import frappe
from frappe import _

from ksa_compliance.throw import fthrow

UNIT = 'ZATCA Business Settings'
SIAF = 'Sales Invoice Additional Fields'
HOOK = 'zatca_unit_for_invoice'
NOTE_DOCTYPES = ('Sales Invoice', 'POS Invoice')

NOT_AN_ACTIVE_UNIT = '{0} chose the ZATCA unit {1} for {2}, but it is not an active ZATCA unit of {3}.'


def stored_unit(doctype: str, name: str) -> Optional[str]:
    """The unit stored on the invoice's newest additional fields that has one (every one of an invoice has the same)."""
    if not name:
        return None
    return frappe.db.get_value(
        SIAF,
        {'invoice_doctype': doctype, 'sales_invoice': name, 'business_settings': ['is', 'set']},
        'business_settings',
        order_by='creation desc',
    )


def is_prepared(doctype: str, name: str) -> bool:
    """Whether additional fields were ever made for the invoice (its unit was chosen then, stored or not)."""
    return bool(name) and bool(frappe.db.exists(SIAF, {'invoice_doctype': doctype, 'sales_invoice': name}))


def is_active_unit(unit: Optional[str], company: str) -> bool:
    return bool(unit) and bool(frappe.db.exists(UNIT, {'name': unit, 'company': company, 'status': 'Active'}))


def chosen_unit(doctype: str, name: str, company: str, invoice=None) -> Optional[str]:
    """The Active unit that signs this invoice, when something chose one; None: the company's unit, as before.

    `invoice` is the document when the caller has it (at validate it may not be in the database yet)."""
    stored = stored_unit(doctype, name)
    if stored:
        return stored if is_active_unit(stored, company) else None
    if is_prepared(doctype, name):
        return None  # prepared before K1 by the company's unit: it stays the company's

    original = _original_of(doctype, name, invoice)
    if original:
        unit = stored_unit(doctype, original)
        if unit:
            return unit if is_active_unit(unit, company) else None
        if is_prepared(doctype, original):
            return None

    hooks = frappe.get_hooks(HOOK) or []
    for path in reversed(hooks):
        if invoice is None:
            invoice = frappe.get_doc(doctype, name)
        unit = frappe.get_attr(path)(invoice)
        if not unit:
            continue
        if not is_active_unit(unit, company):
            fthrow(_(NOT_AN_ACTIVE_UNIT).format(path, unit, name, company))
        return unit
    return None


def _original_of(doctype: str, name: str, invoice=None) -> Optional[str]:
    """The invoice a credit note returns (a debit note keeps today's choice of unit)."""
    if doctype not in NOTE_DOCTYPES:
        return None
    if invoice is not None:
        is_return, against = invoice.get('is_return'), invoice.get('return_against')
    else:
        values = frappe.db.get_value(doctype, name, ['is_return', 'return_against'], as_dict=True) or {}
        is_return, against = values.get('is_return'), values.get('return_against')
    return against if is_return and against else None
