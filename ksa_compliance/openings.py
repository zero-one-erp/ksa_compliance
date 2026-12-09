"""Opening invoices stay out of e-invoicing (ZR-2578).

An opening invoice (`is_opening`) is a debt of the system before this one: its sale was invoiced there, so it is never
an e-invoice here, and neither is a credit or debit note on it. The rule is asked at every door:

- `refuse_drafts`: ZATCA is not switched on while the company has openings in draft (both settings' validate; a tool
  that writes the settings row without saving the document calls it itself).
- `refuse_untaxed`: with ZATCA on, an opening is not saved as an invoice. Openings are entered before ZATCA is
  switched on; ZerOne support helps with a missed one. No text sends the user to a journal: real estate's arrears,
  portal and termination do not count one (ZR-2584).
- `refuse_tax_rows`: an opening with a tax row is not submitted, ZATCA on or off.
- `refuse_record`: no ZATCA record is made for one, whoever asks (the record's own before_insert).

Two cases from before this rule:

- An opening ZATCA already accepted. A note on it goes out as it always did, because the invoice ZATCA holds can only
  be corrected there.
- An opening (or a note on one) whose record still waits to be sent. It is held: no run and no button sends it, and
  the record is neither changed nor deleted. The sending list marks it (`held`), and `held_records` lists them all:
  bench --site <site> execute ksa_compliance.openings.held_records
"""

from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import cint, escape_html, flt, get_link_to_form, get_url_to_list

from ksa_compliance.zatca_sending_rules import PENDING_STATUSES, SENT_STATUSES

RECORD = 'Sales Invoice Additional Fields'
INVOICES = ('Sales Invoice', 'POS Invoice')
#: How many drafts the refusal names; the list link shows the rest.
NAMED = 10


class OpeningDraftsLeft(frappe.ValidationError):
    """ZATCA cannot be switched on yet: the company has opening invoices in draft."""


class OpeningNotAnEInvoice(frappe.ValidationError):
    """An opening invoice, or a note on one, was about to become an e-invoice."""


def _is_note(doc) -> bool:
    return bool(cint(doc.get('is_return')) or cint(doc.get('is_debit_note')))


def _openings_under(doc) -> list[str]:
    """The opening invoices a note is on: the one it returns, and those in its extra references."""
    if not _is_note(doc):
        return []
    names = {doc.get('return_against')}
    names.update(row.get('sales_invoice') for row in doc.get('custom_return_against_additional_references') or [])
    names.discard(None)
    names.discard('')
    if not names:
        return []
    return frappe.get_all(doc.doctype, filters={'name': ['in', list(names)], 'is_opening': 'Yes'}, pluck='name')


def _zatca_has(doctype: str, name: str) -> bool:
    return bool(
        frappe.db.exists(
            RECORD,
            {'sales_invoice': name, 'invoice_doctype': doctype, 'integration_status': ['in', list(SENT_STATUSES)]},
        )
    )


def kept_from_zatca(doc) -> bool:
    """Whether `doc` is an opening, or a note on one, that gets no ZATCA record."""
    under = _openings_under(doc)
    if under:
        return not all(_zatca_has(doc.doctype, name) for name in under)
    return doc.get('is_opening') == 'Yes'


def _zatca_is_on(company: str) -> bool:
    from ksa_compliance.ksa_compliance.doctype.zatca_business_settings.zatca_business_settings import (
        ZATCABusinessSettings,
    )
    from ksa_compliance.ksa_compliance.doctype.zatca_phase_1_business_settings.zatca_phase_1_business_settings import (
        ZATCAPhase1BusinessSettings,
    )

    return ZATCABusinessSettings.is_enabled_for_company(company) or ZATCAPhase1BusinessSettings.is_enabled_for_company(
        company
    )


def _refuse(message: str) -> None:
    frappe.throw(message, OpeningNotAnEInvoice, title=_('Opening balance'))


def refuse_untaxed(doc) -> None:
    """Sales Invoice and POS Invoice `validate` with ZATCA on and no tax row: an opening hears what to do instead."""
    if not kept_from_zatca(doc):
        return
    if _is_note(doc):
        _refuse(
            _(
                'With e-invoicing on, an opening balance is not corrected by a credit or debit note. Do not add a tax row. ZerOne support helps you correct it.'
            )
        )
    _refuse(
        _(
            'With e-invoicing on, an opening balance is not entered as an invoice: opening balances are entered before it is switched on. ZerOne support helps with one that was missed. Do not add a tax row.'
        )
    )


def refuse_tax_rows(doc, method=None) -> None:
    """Sales Invoice and POS Invoice `before_submit`."""
    if not doc.get('taxes') or not kept_from_zatca(doc):
        return
    zatca_on = _zatca_is_on(doc.company)
    if _is_note(doc):
        # Nothing is sent with ZATCA off: a note may take back the tax a taxed opening of before put in the books.
        under = _openings_under(doc)
        if not zatca_on and under and frappe.db.exists(
            'Sales Taxes and Charges', {'parenttype': doc.doctype, 'parent': ['in', under]}
        ):
            return
        _refuse(
            _(
                'A credit or debit note on an opening balance carries no tax: the tax belongs to the invoice of the previous system. ZerOne support helps you correct the balance.'
            )
        )
    if zatca_on:
        _refuse(
            _(
                'An opening balance carries no tax and is not sent to the authority. Opening balances are entered before e-invoicing is switched on. ZerOne support helps with one that was missed.'
            )
        )
    _refuse(
        _('An opening balance carries no tax: it was invoiced in the previous system. Remove the tax rows, then submit.')
    )


def is_held(doctype: str, name: str) -> bool:
    """Whether the document `name` is kept from ZATCA, so a record of it made before this rule is not sent."""
    return bool(frappe.db.exists(doctype, name)) and kept_from_zatca(frappe.get_doc(doctype, name))


def held_message(name: str) -> str:
    return _('{0} is an opening balance or a note on one: it is not sent to the authority.').format(escape_html(name))


def refuse_record(doctype: str, name: str) -> None:
    """The ZATCA record's `before_insert`, before it writes anything."""
    if is_held(doctype, name):
        _refuse(held_message(name))


def held_records(company: str | None = None) -> list[dict]:
    """Read only, for the accountant: the records made before this rule that wait and are held, oldest first.

    «Resend» was tried at least once: ask ZATCA's portal whether the invoice arrived before deciding about it.
    """
    out = []
    for doctype in (*INVOICES, 'Payment Entry'):
        inv = f'`tab{doctype}`'
        # Only these can be held; held_records then asks the rule itself.
        maybe = f"ifnull({inv}.is_opening, 'No') = 'Yes'"
        if doctype != 'Payment Entry':
            # A note on an opening: the invoice it returns, or one of its extra references (_openings_under)
            maybe += f""" or exists (select 1 from {inv} opening
                    where opening.name = {inv}.return_against and opening.is_opening = 'Yes')
                or exists (select 1 from `tabZATCA Return Against Reference` ref
                    join {inv} opening on opening.name = ref.sales_invoice and opening.is_opening = 'Yes'
                    where ref.parent = {inv}.name and ref.parenttype = %(doctype)s)"""
        rows = frappe.db.sql(
            f"""select {inv}.name as invoice, {inv}.company, {inv}.posting_date, siaf.name as record,
                    siaf.integration_status as status, siaf.last_attempt
                from `tab{RECORD}` siaf join {inv} on {inv}.name = siaf.sales_invoice
                where siaf.invoice_doctype = %(doctype)s and siaf.is_latest = 1 and siaf.docstatus = 0
                    and siaf.integration_status in %(pending)s and ({maybe})
                    and (%(company)s is null or {inv}.company = %(company)s)
                order by siaf.creation""",
            {'doctype': doctype, 'pending': tuple(PENDING_STATUSES), 'company': company},
            as_dict=True,
        )
        out += [{'doctype': doctype, **row} for row in rows if is_held(doctype, row.invoice)]
    return out


def accepted_by_zatca(company: str | None = None, from_date=None, to_date=None) -> dict:
    """Read only, numbers only: the submitted openings, and notes on one, that ZATCA holds, by posting date.

    The VAT papers (zerone_business, zerone_real_estate) leave both out of their totals and say so with these numbers.
    They read no POS Invoice, so neither does this: its consolidated Sales Invoice, without the mark, is in their totals.
    It checks no permission, and with no company it counts the whole site:
    bench --site <site> execute ksa_compliance.openings.accepted_by_zatca
    """
    documents, vat = frappe.db.sql(
        f"""select count(*), sum(inv.base_total_taxes_and_charges)
            from `tabSales Invoice` inv left join `tabSales Invoice` opening on opening.name = inv.return_against
            where inv.docstatus = 1 and (inv.is_opening = 'Yes'
                    or (opening.is_opening = 'Yes' and (inv.is_return = 1 or inv.is_debit_note = 1)))
                and (%(company)s is null or inv.company = %(company)s)
                and (%(from_date)s is null or inv.posting_date >= %(from_date)s)
                and (%(to_date)s is null or inv.posting_date <= %(to_date)s)
                and exists (select 1 from `tab{RECORD}` siaf where siaf.sales_invoice = inv.name
                    and siaf.invoice_doctype = 'Sales Invoice' and siaf.is_latest = 1
                    and siaf.integration_status in %(sent)s)""",
        {'sent': tuple(SENT_STATUSES), 'company': company, 'from_date': from_date, 'to_date': to_date},
    )[0]
    return {'documents': cint(documents), 'vat': flt(vat)}


def never_sent_sql(inv: str) -> str:
    """`kept_from_zatca` as SQL on `inv` (a table of INVOICES), for a list of invoices with no record. A note goes by the
    opening it returns, and without one by its own mark; its extra references are not read. An ordinary invoice can keep
    a `return_against` («Is Debit Note» ticked, then not), so the note's own flag counts. Needs %(doctype)s and
    %(accepted)s (SENT_STATUSES)."""
    note = f'{inv}.is_return = 1'
    if inv == '`tabSales Invoice`':  # a POS Invoice has no debit note
        note = f'({note} or {inv}.is_debit_note = 1)'
    under = f"from {inv} opening where {note} and opening.name = {inv}.return_against and opening.is_opening = 'Yes'"
    return f"""(case when exists (select 1 {under}) then not exists (select 1 {under}
            and exists (select 1 from `tab{RECORD}` had where had.sales_invoice = opening.name
                and had.invoice_doctype = %(doctype)s and had.integration_status in %(accepted)s))
        else ifnull({inv}.is_opening, 'No') = 'Yes' end)"""


def never_sent(doctype: str, names: list[str]) -> set[str]:
    """Those of `names` that are an opening or a note on one: with no record, none is missing. Checks no permission."""
    if doctype not in INVOICES or not names:
        return set()
    inv = f'`tab{doctype}`'
    rows = frappe.db.sql(
        f'select {inv}.name from {inv} where {inv}.name in %(names)s and {never_sent_sql(inv)}',
        {'names': tuple(names), 'doctype': doctype, 'accepted': tuple(SENT_STATUSES)},
    )
    return {name for (name,) in rows}


def refuse_drafts(company: str) -> None:
    """ZATCA is about to be switched on for `company`."""
    drafts = {doctype: names for doctype in INVOICES if (names := _drafts(doctype, company))}
    if not drafts:
        return
    query = urlencode({'company': company, 'is_opening': 'Yes', 'docstatus': 0})
    lists = [f'<a href="{get_url_to_list(doctype)}?{escape_html(query)}">{_(doctype)}</a>' for doctype in drafts]
    named = [get_link_to_form(doctype, name) for doctype, names in drafts.items() for name in names][:NAMED]
    frappe.throw(
        _(
            'E-invoicing cannot be switched on yet. Opening invoices still in draft for {0}: {1}. Submit them first; ZerOne support helps with one that cannot be submitted or is not needed. They are in the list {2}. The first ones: {3}'
        ).format(escape_html(company), sum(map(len, drafts.values())), ', '.join(lists), ', '.join(named)),
        OpeningDraftsLeft,
        title=_('Opening invoices in draft'),
    )


def _drafts(doctype: str, company: str) -> list[str]:
    return frappe.get_all(
        doctype,
        filters={'company': company, 'is_opening': 'Yes', 'docstatus': 0},
        pluck='name',
        order_by='creation asc',
    )
