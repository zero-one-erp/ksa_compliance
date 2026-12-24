"""The charges of a sale's taxes table (a delivery, a service charge) as its e-invoice declares them (D-20261224-904).

ERPNext keeps them beside the VAT, in one table and one total, and the XML stated that total as the VAT: 21.25 over a
breakdown of 11.25, which ZATCA refuses (BR-CO-14). A charge by rate was in the breakdown too: ZATCA warns of that
(BR-S-09) and takes the invoice, with the charge declared as VAT. Its XML Implementation Standard v1.2 has a place for a
charge: on the document (BG-21; 9.4, p. 18), taxed as the goods it comes with. It enters the taxable amount and the VAT
of their category (BR-S-08, BR-S-09) and the total before VAT (BR-CO-13). Which rows are charges is `tax_rows`' rule, as
for the QR code.
"""

import re

import frappe
from frappe import _
from frappe.utils import comma_and, flt, fmt_money, rounded, strip_html

from ksa_compliance import tax_rows
from ksa_compliance.ksa_compliance.doctype.zatca_business_settings.zatca_business_settings import ZATCABusinessSettings

from .models import AllowanceCharge
from .service import dataclass_to_frappe_dict

# A charge always has a reason and its code (BR-KSA-19, BR-KSA-21), of the list UNTDID 7161
REASON_CODES = (
    ('DL', re.compile(r'توصيل|(?i:deliver|courier)')),  # Delivery
    ('SAA', re.compile(r'شحن|(?i:shipp|freight)')),  # Shipping and handling
)
OTHER_SERVICES = 'ADR'
SIAF = 'Sales Invoice Additional Fields'


def split(doc) -> tuple[list, list]:
    """(the VAT rows of the document's taxes table, its charges).

    A prepayment's rows are all its VAT. So are a credit note's, as they were before this rule, where its sale held a
    charge that no e-invoice can declare: the note states what the sale did."""
    rows = doc.get('taxes') or []
    if doc.doctype == 'Payment Entry':
        return rows, []
    vat, charges = tax_rows.split(rows)
    untaxed, below = _undeclarable(doc, vat, charges, any(tax_rows.amount(row) for row in vat))
    return (rows, []) if _sold_with(doc, untaxed + below) else (vat, charges)


def beside_the_lines(doc) -> set:
    """The rows, by name, whose rate is no VAT of a line's own: the charges, and a VAT that is taken on one alone."""
    vat, charges = split(doc)
    places = {flt(row.idx) for row in charges}
    on_one = [row for row in vat if row.charge_type == 'On Previous Row Amount' and flt(row.row_id) in places]
    return {row.name for row in charges + on_one}


def line_tax_rates(doc) -> dict[str, list[float]]:
    """Each invoice line's own VAT rates (one per VAT row), by the line's row name.

    Read from ERPNext's Item Wise Tax Detail rows (`item_wise_tax_details`: one per line and tax row, the rate ERPNext
    taxed that line at, from the line's own Item Tax Template). Not from the line's `tax_rate` / `tax_amount`: ERPNext's
    regional `update_itemised_tax_data` fills those per item code, so every line of an item carries the rate of its
    first line. One item on a 15% line and two 0% lines then had its 0% lines divided by 1.15, and the XML stated
    38.66 / 42.58 for a bill of 40.54 / 44.46 (BR-CO-13, BR-CO-15). Empty when the invoice has no such rows.
    A charge of the same table has them too, and its rate is no VAT: a service charge of 10% made each line's rate 25%.
    """
    taxes = {tax.name: tax for tax in doc.get('taxes') or []}
    beside = beside_the_lines(doc)
    rates: dict[str, list[float]] = {}
    for detail in doc.get('item_wise_tax_details') or []:
        tax = taxes.get(detail.get('tax_row'))
        if tax is not None and tax.get('category') == 'Valuation':  # as ERPNext's get_itemised_tax leaves them out
            continue
        if detail.get('tax_row') in beside:
            continue
        rates.setdefault(detail.get('item_row'), []).append(flt(detail.get('rate')))
    return rates


def declared_charges(doc) -> frappe._dict:
    """What an invoice's signed XML states of its charges, for what shows the invoice beside its QR code (zerone_print
    asks through its hook): the ``rows`` (each one's name and amount), their ``total``, and ``base_total`` in the
    company's currency; and with them the lines' own VAT ``rates`` (ERPNext's `tax_rate` on a line adds a charge's 10%
    to its 15%).

    Empty where the XML declares none: it was signed before this rule, or its company is in Phase 1 and sends none. A
    draft shows as it will once it is submitted."""
    found = frappe._dict(rows=[], total=0.0, base_total=0.0, rates={})
    declared = _declared(doc)
    if declared and _declares_them(doc):
        found.rows = [frappe._dict(name=_name(row), amount=abs(flt(tax_rows.amount(row), 2))) for row in declared]
        found.total = flt(sum(row.amount for row in found.rows), 2)
        found.base_total = abs(flt(sum(map(_base_amount, declared)), 2))
        found.rates = {line: sum(rates) for line, rates in line_tax_rates(doc).items()}
    return found


def declare(doc, tax_categories: dict, tax_total: frappe._dict) -> list[frappe._dict]:
    """The document's charges for the XML, each entered in the VAT subtotal of the goods that it comes with.

    One that the table leaves out of the VAT cannot be declared beside goods that are taxed, nor one that takes money
    off: the invoice is refused, which undoes its submission."""
    vat, charges = split(doc)
    taxed_goods = any(subtotal.tax_category.percent for subtotal in tax_total.tax_subtotal)
    untaxed, below = _undeclarable(doc, vat, charges, taxed_goods)
    if (untaxed or below) and not _sold_with(doc, untaxed + below):
        _refuse(doc, untaxed, below)

    entries = []
    for row in _declared(doc):
        for subtotal, part in _by_category(doc, row, tax_categories, tax_total):
            for total in (subtotal, tax_total):
                total.taxable_amount += part
                total.tax_amount += part * flt(subtotal.tax_category.percent) / 100
            entry = AllowanceCharge(
                tax_category=subtotal.tax_category,
                amount=part,
                charge_indicator='true',
                allowance_charge_reason=_name(row),
                allowance_charge_reason_code=_reason_code(row),
            )
            entries.append(dataclass_to_frappe_dict(entry))
    return entries


def before_the_charges(doc, item) -> float | None:
    """A line's amount before VAT where its price holds a declared charge too: ERPNext's own net, with the line's share
    of the invoice's discount back on it. None where the prices hold no charge."""
    if not any(row.get('included_in_print_rate') for row in _declared(doc)):
        return None
    return abs(flt(flt(item.net_amount) + flt(item.get('distributed_discount_amount')), 2))


def vat_total(doc, field: str) -> float:
    """`total_taxes_and_charges`, or its `base_` twin in the company's currency, without the declared charges."""
    in_company_currency = field.startswith('base_')
    declared = sum(_base_amount(row) if in_company_currency else tax_rows.amount(row) for row in _declared(doc))
    return abs(flt(flt(doc.get(field)) - declared, 2))


def _declared(doc) -> list:
    """The charges that the VAT is taken on too, or that come with goods at 0%."""
    vat, charges = split(doc)
    sign = -1 if doc.get('is_return') else 1
    at_zero = not any(tax_rows.amount(row) for row in vat)
    return [row for row in charges if sign * tax_rows.amount(row) > 0 and (at_zero or _taxed(row, vat))]


def _taxed(charge, vat: list) -> bool | None:
    """Whether the VAT is taken on a charge too: a VAT row that stands over it takes something. None where that cannot
    be told: the VAT is an amount, as a web shop's order brings it, which does not say on what."""
    told = False
    for row in vat:
        if not tax_rows.amount(row):
            continue
        way, place = row.get('charge_type'), flt(row.get('row_id'))
        if way == 'On Previous Row Total' and place >= flt(charge.get('idx')):
            return True
        if way == 'On Previous Row Amount' and place == flt(charge.get('idx')):
            return True
        if way == 'Actual':
            told = None
    return told


def _undeclarable(doc, vat: list, charges: list, taxed_goods: bool) -> tuple[list, list]:
    """(the charges without VAT beside goods that are taxed, those that take money off)."""
    sign = -1 if doc.get('is_return') else 1
    return (
        [row for row in charges if taxed_goods and sign * tax_rows.amount(row) > 0 and _taxed(row, vat) is False],
        [row for row in charges if sign * tax_rows.amount(row) < 0],
    )


def _sold_with(doc, rows: list) -> bool:
    """Whether a credit note gives back a sale that held these rows itself."""
    if not (rows and doc.get('is_return') and doc.get('return_against')):
        return False
    sold = frappe.get_all(
        'Sales Taxes and Charges',
        filters={'parenttype': doc.doctype, 'parent': doc.return_against},
        pluck='account_head',
    )
    return all(row.account_head in sold for row in rows)


def _by_category(doc, row, tax_categories: dict, tax_total: frappe._dict) -> list[tuple]:
    """[(subtotal, its part of a charge)]: all of it, or what ERPNext spread over the lines of each category."""
    amount, subtotals = abs(flt(tax_rows.amount(row), 2)), tax_total.tax_subtotal
    if len(subtotals) == 1:
        return [(subtotals[0], amount)]
    spread = {}
    for detail in doc.get('item_wise_tax_details') or []:
        if detail.get('tax_row') == row.name:
            spread[detail.get('item_row')] = spread.get(detail.get('item_row'), 0) + flt(detail.get('amount'))
    # The subtotals are in the order of their categories (`create_tax_total`)
    shares = [abs(sum(spread.get(line.row, 0) for line in group.items)) for group in tax_categories.values()]
    if not sum(shares):
        shares = [abs(subtotal.taxable_amount) for subtotal in subtotals]
    parts = [rounded(amount * share / (sum(shares) or 1), 2) for share in shares]
    largest = parts.index(max(parts))
    parts[largest] = rounded(parts[largest] + amount - sum(parts), 2)
    return [(subtotal, part) for subtotal, part in zip(subtotals, parts) if part]


def _refuse(doc, untaxed: list, below: list) -> None:
    if untaxed:
        # What the seller charges for bringing the goods is part of their price (GCC VAT Agreement, Article 26), and so
        # is its VAT of theirs
        why = _('The taxes table holds {0} without VAT, and the authority refuses such an invoice.').format(
            comma_and([f'«{_name(row)}»' for row in untaxed], add_quotes=False)
        )
        then = _('Remove it from the table and add it to the items as a service, then submit the invoice.')
    else:
        amount = fmt_money(abs(tax_rows.amount(below[0])), 2, doc.get('currency'))
        why = _('{0} in the taxes table takes {1} off the invoice, and an e-invoice has no place for that.').format(
            f'«{_name(below[0])}»', amount
        )
        then = _('Remove the row, and if it is a discount enter it as one, then submit the invoice.')
    title = _('Invoice not submitted')
    if frappe.db.exists(SIAF, {'sales_invoice': doc.name, 'invoice_doctype': doc.doctype}):
        # «Fix Rejection» of a sale that ZATCA refused: its table can no longer be changed
        title = _('Invoice not sent again')
        then = _('This invoice is already submitted: issue a credit note for it, then a new invoice without that row.')
    frappe.throw(f'{why} {then}', title=title)


def _declares_them(doc) -> bool:
    if doc.docstatus == 0:
        return ZATCABusinessSettings.is_enabled_for_company(doc.company)
    latest = {'sales_invoice': doc.name, 'invoice_doctype': doc.doctype, 'is_latest': 1}
    return 'ChargeTotalAmount' in (frappe.db.get_value(SIAF, latest, 'invoice_xml') or '')


def _name(row) -> str:
    return ' '.join(strip_html(str(row.description or row.account_head)).split())


def _reason_code(row) -> str:
    words = f'{row.description or ""} {row.account_head or ""}'
    return next((code for code, says_it in REASON_CODES if says_it.search(words)), OTHER_SERVICES)


def _base_amount(row) -> float:
    """`tax_rows.amount` in the company's currency."""
    after = row.get('base_tax_amount_after_discount_amount')
    return flt(row.get('base_tax_amount') if after is None else after)
