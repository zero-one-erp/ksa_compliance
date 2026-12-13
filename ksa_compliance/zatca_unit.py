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
  4. None: the caller takes the company's default unit (ZATCABusinessSettings.for_company → `default_unit`). A second
     unit (K2) signs only what steps 1-3 give it.

The default unit (K2, Dot 13 Dec 2026, «a»): the Active unit marked `is_default_unit`, exactly one per company, never
inferred from age or revoke order. The mark is set only:
  - on the company's first unit ever, when it is made (and by the K2 patch on each company's one existing unit); once
    a company has had a default, never by creation order again;
  - on a unit made by «Create New» from the revoked default unit (`replaces_unit`), while no other Active unit holds
    the mark: the store's unit renewed is still the store's default, because it names the unit it replaces. Beside
    another Active unit this is a move of the default, so only for whom `MAY_MOVE` allows; anyone else's is refused;
  - by `set_default_unit` (the platform owner's action, the cut-over tool), audited on both units, only for whom
    `MAY_MOVE` allows.
`MAY_MOVE` (hook `zatca_may_move_default_unit`): an app says who may move the default (zerone_business: the platform
owner only, never a System Manager). With none declared, nobody may.
While Active units exist and none is the default (the default was revoked, its replacement not made yet), an invoice
nothing chose is refused, never given to another unit.
With one unit per company and no hook, every answer is that unit: behaviour is unchanged.
"""

from typing import Optional

import frappe
from frappe import _
from frappe.utils import cint

from ksa_compliance.throw import fthrow

UNIT = 'ZATCA Business Settings'
SIAF = 'Sales Invoice Additional Fields'
HOOK = 'zatca_unit_for_invoice'
MAY_MOVE = 'zatca_may_move_default_unit'
NOTE_DOCTYPES = ('Sales Invoice', 'POS Invoice')

NOT_AN_ACTIVE_UNIT = '{0} chose the ZATCA unit {1} for {2}, but it is not an active ZATCA unit of {3}.'
NO_DEFAULT_UNIT = (
    '{0} has active ZATCA units but none is its default unit, so an invoice that no till chose cannot be signed. '
    'Create the replacement of the revoked default unit, or make one of its units the default.'
)
TWO_DEFAULT_UNITS = '{0} has more than one default ZATCA unit ({1}). Only one may be the default.'
MARK_THE_DEFAULT_FIRST = (
    '{0} has active ZATCA units and none is its default unit. Make one of them the default before adding another.'
)
MOVED_ONLY_BY_ITS_ACTION = 'The default ZATCA unit is changed only by its own action, which records who moved it.'
NOT_ACTIVE_TO_BE_DEFAULT = 'The ZATCA unit {0} is not active, so it cannot be the default unit.'
REPLACE_THE_DEFAULT_FIRST = (
    '{0} has no active default ZATCA unit: make the replacement of its revoked default unit first (Create New from it).'
)
KEEP_THE_UNIT_NAME = (
    "The replacement of {0}'s default ZATCA unit {1} keeps its unit name {2}: only the same unit, renewed, takes the default."
)
NOT_YOURS_TO_MOVE = 'Only the platform owner can move the default ZATCA unit of {0}, or make the replacement of its revoked default unit while another unit is active.'
DEFAULT_MOVED = 'Default ZATCA unit of {0} moved from {1} to {2} by {3}'
DEFAULT_CARRIED = 'Default ZATCA unit of {0}: carried from {1}, which this unit replaces'
DEFAULT_SET = 'Default ZATCA unit of {0}: its first unit'


def default_unit(company: str, strict: bool = True) -> Optional[str]:
    """The company's default unit: its Active unit marked `is_default_unit`. A company that never had a mark (before
    the K2 patch) and has one Active unit: that unit, as before K2. No Active unit: None. Active units without a default
    (or two): refused, or None when not `strict` (a screen showing the units)."""
    active = frappe.get_all(UNIT, filters={'company': company, 'status': 'Active'}, fields=['name', 'is_default_unit'])
    marked = sorted(row.name for row in active if cint(row.is_default_unit))
    if len(marked) == 1:
        return marked[0]
    if not active:
        return None
    if not marked and len(active) == 1 and not frappe.db.exists(UNIT, {'company': company, 'is_default_unit': 1}):
        return active[0].name
    if strict:
        if marked:
            fthrow(_(TWO_DEFAULT_UNITS).format(company, ', '.join(marked)))
        fthrow(_(NO_DEFAULT_UNIT).format(company))
    return None


def settle_default_mark(doc, others) -> None:
    """On every save of a unit, after the company row is locked and its other Active units read with a lock (`others`,
    with `is_default_unit`): sets the mark of a new unit, and refuses a mark changed by a plain save or a second one."""
    marked_elsewhere = [row.name for row in others if cint(row.is_default_unit)]
    active = doc.status == 'Active'
    if doc.is_new():
        doc.is_default_unit = 0
        if not active or marked_elsewhere:
            return
        # No Active unit holds the mark. It is never given by creation order once the company has had a default
        # (review B of #23): only to its first unit ever, or to the replacement of its revoked default, which beside
        # another Active unit is a move, so with leave (MAY_MOVE).
        if _replaces_the_default(doc):
            if others and not may_move_default_unit():
                fthrow(_(NOT_YOURS_TO_MOVE).format(doc.company))
            kept = (frappe.db.get_value(UNIT, doc.replaces_unit, 'company_unit') or '').strip()
            if (doc.company_unit or '').strip() != kept:
                fthrow(_(KEEP_THE_UNIT_NAME).format(doc.company, doc.replaces_unit, kept))
            doc.is_default_unit = 1
        elif others:
            fthrow(_(MARK_THE_DEFAULT_FIRST).format(doc.company))
        elif frappe.db.exists(UNIT, {'company': doc.company, 'is_default_unit': 1}):
            fthrow(_(REPLACE_THE_DEFAULT_FIRST).format(doc.company))
        else:
            doc.is_default_unit = 1
        return
    if doc.has_value_changed('is_default_unit'):
        fthrow(_(MOVED_ONLY_BY_ITS_ACTION))
    if active and cint(doc.is_default_unit) and marked_elsewhere:
        fthrow(_(TWO_DEFAULT_UNITS).format(doc.company, ', '.join([doc.name] + marked_elsewhere)))


def _replaces_the_default(doc) -> bool:
    """Whether the new unit was made by «Create New» from the company's revoked default unit."""
    replaced = doc.get('replaces_unit')
    return bool(replaced) and bool(frappe.db.exists(
        UNIT, {'name': replaced, 'company': doc.company, 'status': 'Revoked', 'is_default_unit': 1}))


def may_move_default_unit() -> bool:
    """Whether the session may move a company's default unit: an app's `MAY_MOVE` hook says yes (none declared: no)."""
    return any(frappe.get_attr(path)() for path in frappe.get_hooks(MAY_MOVE) or [])


def set_default_unit(unit: str) -> dict:
    """Makes `unit` its company's default unit: the platform owner's action and the cut-over tool call this, never a
    plain save. Not whitelisted, and refused unless `MAY_MOVE` allows. Recorded on both units (who, when, from → to)."""
    row = frappe.db.get_value(UNIT, unit, ['name', 'company', 'status'], as_dict=True)
    if not row or row.status != 'Active':
        fthrow(_(NOT_ACTIVE_TO_BE_DEFAULT).format(unit))
    if not may_move_default_unit():
        fthrow(_(NOT_YOURS_TO_MOVE).format(row.company))
    frappe.db.get_value('Company', row.company, 'name', for_update=True)
    previous = [r[0] for r in frappe.db.get_values(
        UNIT, {'company': row.company, 'is_default_unit': 1, 'name': ['!=', unit]}, 'name', for_update=True)]
    for name in previous:
        frappe.db.set_value(UNIT, name, 'is_default_unit', 0)
    frappe.db.set_value(UNIT, unit, 'is_default_unit', 1)
    note = DEFAULT_MOVED.format(row.company, ', '.join(previous) or '-', unit, frappe.session.user)
    for name in previous + [unit]:
        frappe.get_doc(UNIT, name).add_comment('Info', note)
    return {'company': row.company, 'default_unit': unit, 'previous': previous}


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
