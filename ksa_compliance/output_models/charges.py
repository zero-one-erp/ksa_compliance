"""The charges of a sale's taxes table (a delivery, a service charge) as its e-invoice declares them (D-20261224-904).

ERPNext keeps them beside the VAT, in one table and one total, and the XML stated that total as the VAT: 21.25 over a
breakdown of 11.25, which ZATCA refuses (BR-CO-14). A charge by rate was in the breakdown too: ZATCA warns of that
(BR-S-09) and takes the invoice, with the charge declared as VAT. Its XML Implementation Standard v1.2 has a place for a
charge: on the document (BG-21; 9.4, p. 18), taxed as the goods it comes with. It enters the taxable amount and the VAT
of a category (BR-S-08, BR-S-09) and the total before VAT (BR-CO-13). Which rows are charges is `tax_rows`' rule, as for
the QR code. What VAT a charge has is what ERPNext took on it, line by line.
"""

import re

import frappe
from frappe import _
from frappe.utils import comma_and, flt, fmt_money, rounded, strip_html

from ksa_compliance import tax_rows
from ksa_compliance.ksa_compliance.doctype.zatca_business_settings.zatca_business_settings import ZATCABusinessSettings
from ksa_compliance.standard_doctypes.tax_category import map_tax_category

from .models import AllowanceCharge, TaxCategory, TaxSubtotal
from .service import dataclass_to_frappe_dict
from .tax import is_on, of_the_goods

# A charge always has a reason and its code (BR-KSA-19, BR-KSA-21), of the list UNTDID 7161
REASON_CODES = (
    ('DL', re.compile(r'توصيل|(?i:deliver|courier)')),  # Delivery
    ('SAA', re.compile(r'شحن|(?i:shipp|freight)')),  # Shipping and handling
)
OTHER_SERVICES = 'ADR'
SIAF = 'Sales Invoice Additional Fields'


def vat_of_the_goods(doc) -> list:
    return _judged(doc).goods


def vat_accounts(doc) -> list:
    """The accounts of the goods' VAT where the table holds a charge too: an item's tax template can have a rate for each
    (100% for a tobacco fee, 15% for the VAT)."""
    goods = vat_of_the_goods(doc)
    return [] if len(goods) == len(doc.get('taxes') or []) else [row.account_head for row in goods]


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
    own = {tax.name for tax in vat_of_the_goods(doc)}
    rates: dict[str, list[float]] = {}
    for detail in doc.get('item_wise_tax_details') or []:
        tax = taxes.get(detail.get('tax_row'))
        if tax is not None and tax.get('category') == 'Valuation':  # as ERPNext's get_itemised_tax leaves them out
            continue
        of_line = rates.setdefault(detail.get('item_row'), [])
        if tax is None or tax.name in own:
            of_line.append(flt(detail.get('rate')))
    return rates


def declared_charges(doc) -> frappe._dict:
    """What an invoice's signed XML states of its charges, for what shows the invoice beside its QR code (zerone_print
    asks through its hook): the ``rows`` (each one's name and amount), their ``total``, and ``base_total`` in the
    company's currency; and with them the lines' own VAT ``rates`` (ERPNext's `tax_rate` on a line adds a charge's 10%
    to its 15%).

    Empty where the XML declares none: it was signed before this rule, or its company is in Phase 1 and sends none. A
    draft shows as it will once it is submitted."""
    found = frappe._dict(rows=[], total=0.0, base_total=0.0, rates={})
    declared = [row for row, _parts in _judged(doc).declared]
    if declared and _declares_them(doc):
        found.rows = [frappe._dict(name=_name(row), amount=abs(flt(tax_rows.amount(row), 2))) for row in declared]
        found.total = flt(sum(row.amount for row in found.rows), 2)
        found.base_total = abs(flt(sum(map(_base_amount, declared)), 2))
        found.rates = {line: sum(rates) for line, rates in line_tax_rates(doc).items()}
    return found


def declare(doc, tax_categories: dict, tax_total: frappe._dict) -> list[frappe._dict]:
    """The document's charges for the XML, each entered in the VAT subtotals of the VAT that it has.

    One that the table leaves out of the VAT cannot be declared beside goods that are taxed, nor one that takes money
    off: the invoice is refused, which undoes its submission."""
    subtotals, entries = tax_total.tax_subtotal, []
    # The subtotals are in the order of their categories (`create_tax_total`)
    places = {line.row: place for place, group in enumerate(tax_categories.values()) for line in group.items}
    percents = {line: flt(subtotals[place].tax_category.percent) for line, place in places.items()}
    judged = _judged(doc, percents)
    if judged.untaxed or judged.below:
        _refuse(doc, judged.untaxed, judged.below)
    for row, parts in judged.declared:
        shares = dict.fromkeys(range(len(subtotals)), 0.0)
        for part in parts:
            # Not always at the line's own rate: a delivery can have its VAT beside goods at 0%
            own = part.rate in (0, percents[part.line])
            place = places[part.line] if own else _place_at(part.rate, subtotals)
            shares[place] = shares.get(place, 0.0) + part.share
        for place, amount in _split(abs(flt(tax_rows.amount(row), 2)), shares).items():
            subtotal = subtotals[place]
            for total in (subtotal, tax_total):
                total.taxable_amount += amount
                total.tax_amount += amount * flt(subtotal.tax_category.percent) / 100
            entry = AllowanceCharge(
                tax_category=subtotal.tax_category,
                amount=amount,
                charge_indicator='true',
                allowance_charge_reason=_name(row),
                allowance_charge_reason_code=_reason_code(row),
            )
            entries.append(dataclass_to_frappe_dict(entry))
    return entries


def line_amounts(doc) -> dict[str, frappe._dict]:
    """The lines' amounts beside declared charges, by their row names: ``net``, which is below 0 where the invoice's
    discount is larger than the goods and comes off the charges too, and where the prices hold a declared charge
    ``before``, the amount before the VAT and that discount. Empty where the XML declares no charge."""
    declared = [row for row, _parts in _judged(doc).declared]
    sign, held = -1 if doc.get('is_return') else 1, any(row.get('included_in_print_rate') for row in declared)
    amounts = {}
    for item in doc.items if declared else []:
        before = abs(flt(flt(item.net_amount) + flt(item.get('distributed_discount_amount')), 2)) if held else None
        amounts[item.name] = frappe._dict(net=sign * flt(item.net_amount), before=before)
    return amounts


def vat_total(doc, field: str) -> float:
    """`total_taxes_and_charges`, or its `base_` twin in the company's currency, without the declared charges."""
    amount = _base_amount if field.startswith('base_') else tax_rows.amount
    return abs(flt(flt(doc.get(field)) - sum(amount(row) for row, _parts in _judged(doc).declared), 2))


def _judged(doc, percents: dict | None = None) -> frappe._dict:
    """The document's taxes table: the VAT rows of its ``goods``, and its charges: those ``declared``, each with its
    parts, those ``untaxed`` beside goods that are taxed (by the table, or by their categories' ``percents``), and those
    ``below`` 0.

    A prepayment's rows are all its VAT. So are a credit note's, as they were before this rule, where its sale held a
    charge that no e-invoice can declare: the note states what the sale did."""
    if doc.doctype != 'Payment Entry':
        judged = _judge(doc, percents or {})
        if not _sold_with(doc, judged.untaxed + judged.below):
            return judged
    return frappe._dict(goods=doc.get('taxes') or [], declared=[], untaxed=[], below=[])


def _judge(doc, percents: dict) -> frappe._dict:
    vat, charges = tax_rows.split(doc.get('taxes') or [])
    judged = frappe._dict(goods=of_the_goods(vat, charges), declared=[], untaxed=[], below=[])
    sign, spread = -1 if doc.get('is_return') else 1, []
    for charge in charges:
        amount = sign * tax_rows.amount(charge)
        if amount < 0:
            judged.below.append(charge)
        elif amount > 0 and doc.items:  # a till's cart has none at first
            over = [row for row in vat if is_on(row, charge)]
            spread.append((charge, _parts(doc, charge, over, judged.goods, percents)))

    bare = [(charge, parts) for charge, parts in spread if not any(part.rate for part in parts)]
    typed = abs(sum(tax_rows.amount(row) for row in vat if row.charge_type == 'Actual'))
    if typed and bare:
        # A VAT that is typed as an amount does not say on what. It is these charges' if it is what they owe, once the
        # goods have theirs where no row by rate takes it
        lines, alone = bare[0][1], all(row.charge_type == 'Actual' for row in judged.goods)
        if alone:
            typed -= sum(abs(flt(item.net_amount)) * line.own / 100 for item, line in zip(doc.items, lines))
        due = sum(abs(tax_rows.amount(charge)) for charge, _parts in bare) * tax_rows.VAT_RATE / 100
        if abs(typed - due) <= 0.01 * (len(lines) + len(bare)):
            for part in (part for _charge, parts in bare for part in parts):
                part.rate = tax_rows.VAT_RATE
        elif alone and not any(line.own for line in lines):
            # As a web shop's order brings it, with no rate of a line's own: it cannot be told
            spread = [one for one in spread if one not in bare]
    for charge, parts in spread:
        taxed = [part for part in parts if part.share and (part.own or percents.get(part.line))]
        if any(not part.rate for part in taxed):
            judged.untaxed.append(charge)
        elif all(part.own for part in taxed):  # else the goods have no VAT, and ZATCA goes on refusing that
            judged.declared.append((charge, parts))
    return judged


def _parts(doc, charge, over: list, goods: list, percents: dict) -> list[frappe._dict]:
    """A charge by the invoice's lines, as ERPNext spread it over them (`item_wise_tax_details`): each ``line``'s
    ``share``, the ``rate`` of the VAT rows ``over`` the charge on that share, and that of the line's ``own`` VAT."""
    details = {(row.get('item_row'), row.get('tax_row')): row for row in doc.get('item_wise_tax_details') or []}

    def of(line, row, field):
        return flt((details.get((line.name, row.name)) or {}).get(field))

    def rate(line, rows):
        if details:
            return sum(of(line, row, 'rate') for row in rows)
        # A till's cart that is not saved, or an old invoice
        return percents.get(line.name, tax_rows.VAT_RATE) if any(map(tax_rows.amount, rows)) else 0

    shares = [abs(of(line, charge, 'amount')) for line in doc.items]
    if not any(shares):
        shares = [abs(flt(line.net_amount)) for line in doc.items]
    if not any(shares):
        shares[-1] = 1  # as ERPNext does
    return [
        frappe._dict(line=line.name, share=share, rate=rate(line, over), own=rate(line, goods))
        for line, share in zip(doc.items, shares)
    ]


def _sold_with(doc, rows: list) -> bool:
    """Whether a credit note gives back sales that held these rows themselves, without VAT or below 0 there too."""
    if not (rows and doc.get('is_return')):
        return False
    more = [ref.sales_invoice for ref in doc.get('custom_return_against_additional_references') or []]
    sold = set()
    for name in filter(None, [doc.get('return_against'), *more]):
        sale = _judge(frappe.get_doc(doc.doctype, name), {})
        at_zero = [row for row, parts in sale.declared if not any(part.rate for part in parts)]
        sold.update(row.account_head for row in sale.untaxed + at_zero + sale.below)
    return all(row.account_head in sold for row in rows)


def _place_at(rate: float, subtotals: list) -> int:
    """The place of the VAT subtotal at this rate: a new one where no line has it."""
    rates = [flt(subtotal.tax_category.percent) for subtotal in subtotals]
    if rate not in rates:
        rates.append(rate)
        category = TaxCategory(zatca_tax_category_id=map_tax_category(), percent=rate)
        new = TaxSubtotal(taxable_amount=0.0, tax_amount=0.0, total_discount=0.0, tax_category=category)
        subtotals.append(dataclass_to_frappe_dict(new))
    return rates.index(rate)


def _split(amount: float, shares: dict) -> dict:
    """An amount split by these shares, to the halala: the rest goes to the largest."""
    whole = sum(shares.values())
    parts = {place: rounded(amount * share / whole, 2) for place, share in shares.items()}
    largest = max(parts, key=parts.get)
    parts[largest] = rounded(parts[largest] + amount - sum(parts.values()), 2)
    return {place: part for place, part in parts.items() if part}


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
