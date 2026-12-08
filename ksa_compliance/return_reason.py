"""A credit or debit note states why it was issued (ZATCA's BR-KSA-17, an error: ZATCA refuses a note without it).

The reason is the note's own `custom_return_reason`, written by the person who issues it; it goes out as the XML's
InstructionNote. Frappe checks a field's `mandatory_depends_on` in the Desk form only, so every other way a note is
submitted (the Business pages, a list's bulk submit, the API, ERPNext's own code) is checked here, once, at the
submit itself (ZR-2537). Nothing here makes up a reason.
"""

import frappe
from frappe import _
from frappe.utils import cint, cstr, escape_html

from ksa_compliance.ksa_compliance.doctype.zatca_business_settings.zatca_business_settings import ZATCABusinessSettings
from ksa_compliance.zatca_sending_rules import SENT_STATUSES

FIELD = 'custom_return_reason'
NOTE_DOCTYPES = ('Sales Invoice', 'POS Invoice')
#: The field is Data: 140 characters.
MOST = 140


class ReturnReasonMissing(frappe.ValidationError):
    """The note has no reason. A screen can ask for one by this name (the response's exc_type)."""


def _is_note(doc) -> bool:
    return bool(cint(doc.get('is_return')) or cint(doc.get('is_debit_note')))


def require_on_invoice(doc, method=None) -> None:
    """Sales Invoice and POS Invoice `before_submit`: a note an e-invoice is made for has its reason."""
    if not _is_note(doc) or cstr(doc.get(FIELD)).strip():
        return
    # A shift's consolidated note is not sent: its POS Invoices are.
    if doc.doctype == 'Sales Invoice' and cint(doc.get('is_consolidated')):
        return
    if not ZATCABusinessSettings.is_enabled_for_company(doc.company):
        return
    # A device made and signed this one's XML, its reason inside: there is nothing to add here.
    if frappe.db.exists('ZATCA Precomputed Invoice', {'sales_invoice': doc.name}):
        return
    frappe.throw(
        _('Write the reason for this credit or debit note: e-invoicing refuses a note without one.'),
        ReturnReasonMissing,
        title=_('Return/Debit Reason'),
    )


def require_on_delivery_note(doc, method=None) -> None:
    """Delivery Note `before_submit`: with «Issue Credit Note», ERPNext makes and submits the credit note itself, its
    reason copied from the return. Asked here, because ERPNext hides why its own credit note was refused."""
    if not cint(doc.get('is_return')) or not cint(doc.get('issue_credit_note')) or cstr(doc.get(FIELD)).strip():
        return
    if not ZATCABusinessSettings.is_enabled_for_company(doc.company):
        return
    frappe.throw(
        _('Write the reason for the return: it goes on the credit note, and e-invoicing refuses a note without one.'),
        ReturnReasonMissing,
        title=_('Return/Debit Reason'),
    )


def supply(doctype: str, name: str, reason: str | None) -> None:
    """Before a rejected note is made again: it has its reason, or takes the one given now.

    A submitted note's reason cannot be edited and the note cannot be cancelled, so one that went out without a reason
    was rejected every time. Only an empty reason is filled; one already written is never changed.
    """
    if doctype not in NOTE_DOCTYPES:
        return
    fields = ['is_return', FIELD] + (['is_debit_note'] if doctype == 'Sales Invoice' else [])
    note = frappe.db.get_value(doctype, name, fields, as_dict=True, for_update=True)
    if not note or not _is_note(note) or cstr(note.get(FIELD)).strip():
        return
    reason = cstr(reason).strip()[:MOST]
    if not reason:
        frappe.throw(
            _('{0} has no reason, and e-invoicing refuses a note without one. Write the reason, then send it again.').format(name),
            ReturnReasonMissing,
            title=_('Return/Debit Reason'),
        )
    doc = frappe.get_doc(doctype, name)
    doc.check_permission('submit')
    doc.db_set(FIELD, reason)
    doc.add_comment('Info', _('Return reason added after e-invoicing rejected the note: {0}').format(escape_html(reason)))


def notes_without_reason() -> list[dict]:
    """Read only: the submitted notes with no reason that ZATCA has not accepted, oldest first.

    bench --site <site> execute ksa_compliance.return_reason.notes_without_reason

    «Rejected»: open its ZATCA record and press «Fix Rejection», which asks for the reason. A pending Sales Invoice
    note is rejected when it is sent; then the same.
    """
    out = []
    for doctype in NOTE_DOCTYPES:
        notes = {'is_return': 1, 'is_debit_note': 1} if doctype == 'Sales Invoice' else {'is_return': 1}
        rows = frappe.get_all(
            doctype,
            filters={'docstatus': 1, FIELD: ['is', 'not set']},
            or_filters=notes,
            fields=['name', 'company', 'posting_date', 'grand_total'],
        )
        for row in rows:
            record = frappe.db.get_value(
                'Sales Invoice Additional Fields',
                {'sales_invoice': row.name, 'invoice_doctype': doctype, 'is_latest': 1},
                ['name', 'integration_status', 'precomputed'],
                as_dict=True,
            )
            if not record or record.precomputed or record.integration_status in SENT_STATUSES:
                continue
            # Before this field, a POS Invoice's note went out with a fixed text: only a rejected one needs a person.
            if doctype == 'POS Invoice' and record.integration_status != 'Rejected':
                continue
            out.append({'doctype': doctype, **row, 'record': record.name, 'status': record.integration_status})
    return sorted(out, key=lambda row: (str(row['posting_date']), row['name']))
