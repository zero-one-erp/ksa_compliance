from math import copysign

import frappe
from frappe.utils import flt, rounded

from ksa_compliance.standard_doctypes.tax_category import map_tax_category
from .service import get_right_fieldname, dataclass_to_frappe_dict
from .models import TaxCategory, TaxCategoryByItems, TaxTotal, TaxSubtotal, AllowanceCharge, ZatcaTaxCategory

from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice
from erpnext.accounts.doctype.payment_entry.payment_entry import PaymentEntry
from ksa_compliance.invoice import get_zatca_discount_reason_for_allowance

from ksa_compliance import tax_rows
from ksa_compliance.translation import ft
from ksa_compliance.throw import fthrow


def create_tax_categories(
    doc: SalesInvoice | PaymentEntry, item_lines: list, is_tax_included: bool, vat_accounts: list | None = None
) -> dict:
    tax_category_map = frappe._dict()
    sales_taxes_and_charges_template = doc.get(get_right_fieldname('taxes_and_charges', doc.doctype))
    item_tax_templates = [row.item_tax_template for row in item_lines if row.item_tax_template]
    if sales_taxes_and_charges_template and not item_tax_templates:
        tax_category_id = frappe.db.get_value(
            'Sales Taxes and Charges Template', sales_taxes_and_charges_template, 'tax_category'
        )
        if not tax_category_id:
            fthrow(
                msg=ft(
                    'Please set Tax Category on Sales Taxes and Charges Template $sales_taxes_and_charges_template.',
                    sales_taxes_and_charges_template=sales_taxes_and_charges_template,
                )
            )
        zatca_category = frappe.db.get_value('Tax Category', tax_category_id, 'custom_zatca_category')
        if not zatca_category:
            fthrow(
                msg=ft(
                    'Please set custom ZATCA category on Tax Category $tax_category_id.',
                    tax_category_id=tax_category_id,
                )
            )
        tax_category_id = map_tax_category(tax_category_id=tax_category_id)
        tax_category_percent = template_rate(sales_taxes_and_charges_template, tax_category_id)
        tax_category = TaxCategory(
            zatca_tax_category_id=tax_category_id, percent=tax_category_percent, tax_scheme_id='VAT'
        )

        for row in item_lines:
            row.tax_category = dataclass_to_frappe_dict(tax_category)
        tax_category_by_items = TaxCategoryByItems(tax_category=tax_category, items=[row for row in item_lines])
        tax_category_by_items_cls = tax_category_map.setdefault(
            zatca_category + str(tax_category_percent), tax_category_by_items
        )
        return tax_category_map

    check_item_tax_template(doc, item_lines, sales_taxes_and_charges_template)

    for row in item_lines:
        if not row.item_tax_template and sales_taxes_and_charges_template:
            tax_category_id = frappe.db.get_value(
                'Sales Taxes and Charges Template', sales_taxes_and_charges_template, 'tax_category'
            )
            zatca_tax_category = map_tax_category(tax_category_id=tax_category_id)
            tax_category_percent = template_rate(sales_taxes_and_charges_template, zatca_tax_category)
        else:
            zatca_tax_category = map_tax_category(item_tax_template_id=row.item_tax_template)
            tax_category_percent = item_template_rate(row.item_tax_template, vat_accounts)
        tax_category = TaxCategory(
            zatca_tax_category_id=zatca_tax_category, percent=tax_category_percent, tax_scheme_id='VAT'
        )

        row.tax_category = dataclass_to_frappe_dict(tax_category)
        tax_category_by_items = TaxCategoryByItems(tax_category=tax_category, items=[])
        tax_category_by_items_cls = tax_category_map.setdefault(
            zatca_tax_category.tax_category_code + str(tax_category_percent), tax_category_by_items
        )
        tax_category_by_items_cls.items.append(row)
    return tax_category_map


def of_the_goods(vat: list, charges: list) -> list:
    """Of the VAT rows of a table those that its goods bear: not one that is taken on a charge alone, nor, beside a VAT
    by rate, one that is typed as an amount."""
    if not charges:
        return vat
    typed = [row for row in vat if row.charge_type == 'Actual']
    on_one = [
        row for row in vat if row.charge_type == 'On Previous Row Amount' and any(is_on(row, one) for one in charges)
    ]
    return [row for row in vat if row not in typed + on_one] or typed


def is_on(row, charge) -> bool:
    """Whether a VAT row is taken on a charge too: on a total that holds it, or on it alone."""
    place, of = flt(row.row_id), flt(charge.idx)
    if row.charge_type == 'On Previous Row Total':
        return place >= of
    return row.charge_type == 'On Previous Row Amount' and place == of


def template_rate(template: str, category: ZatcaTaxCategory) -> float | None:
    """The VAT rate of a taxes template: that of its goods' VAT row, not of a charge beside it."""
    rows = frappe.get_all(
        'Sales Taxes and Charges',
        filters={'parenttype': 'Sales Taxes and Charges Template', 'parent': template},
        fields=['idx', 'charge_type', 'row_id', 'description', 'account_head', 'rate', 'tax_amount'],
        order_by='idx',
    )
    goods = of_the_goods(*tax_rows.split(rows))
    if rows and not goods:  # it holds charges alone
        return float(tax_rows.VAT_RATE) if category.tax_category_code == 'S' else 0.0
    return goods[0].rate if goods else None


def item_template_rate(template: str, vat_accounts: list | None) -> float | None:
    """The VAT rate of an item's tax template: its rate for one of these accounts, where it has one for a charge too."""
    detail, rate = {'parent': template}, None
    if vat_accounts:
        rate = frappe.db.get_value('Item Tax Template Detail', {**detail, 'tax_type': ['in', vat_accounts]}, 'tax_rate')
    return frappe.db.get_value('Item Tax Template Detail', detail, 'tax_rate') if rate is None else rate


def check_item_tax_template(doc: SalesInvoice, item_lines: list, sales_taxes_and_charges_template: str) -> None:
    invalid_items = [row.item_name for row in item_lines if not row.item_tax_template]
    if invalid_items and not sales_taxes_and_charges_template:
        frappe.throw(
            'Please Include Sales Taxes and Charges Template on invoice\nOr include Item Tax Template on {0}'.format(
                ', '.join(invalid_items)
            )
        )


def create_tax_total(tax_categories: dict) -> dict:
    tax_sub_totals = []
    tax_amount = 0
    taxable_amount = 0
    total_discount = 0
    for key in tax_categories:
        amounts = _get_amounts(tax_categories[key])
        tax_sub_total = TaxSubtotal(
            taxable_amount=amounts.taxable_amount,
            tax_amount=amounts.tax_amount,
            tax_category=tax_categories[key].tax_category,
            total_discount=amounts.total_discount,
        )
        tax_amount += amounts.tax_amount
        taxable_amount += amounts.taxable_amount
        total_discount += amounts.total_discount
        tax_sub_totals.append(tax_sub_total)

    return dataclass_to_frappe_dict(
        TaxTotal(tax_amount=tax_amount, taxable_amount=taxable_amount, tax_subtotal=tax_sub_totals)
    )


def reconcile_tax_total(tax_total: frappe._dict, document_tax: float, lines: int) -> None:
    """Make the VAT subtotals add up to the document's VAT, which the XML states as its TaxTotal and the books carry.

    The subtotals sum the lines' VAT, each rounded; ERPNext puts the rounding difference into the tax row instead
    (with VAT-inclusive prices, so that the lines add up to the prices charged). A bill of 32 + 12 + 8 then said 6.78
    in TaxTotal and 6.77 in its subtotal, and BR-CO-14 (total = sum of subtotals) and BR-CO-15 (inclusive = exclusive +
    sum of subtotals) rejected it. The difference goes to the largest taxed subtotal, which BR-S-09 allows (within 1
    of taxable x rate). A difference beyond a halala a line is not rounding, and is left for validation to report.
    """
    residue = rounded(document_tax - sum(rounded(row.tax_amount, 2) for row in tax_total.tax_subtotal), 2)
    taxed = [row for row in tax_total.tax_subtotal if row.tax_category and row.tax_category.percent]
    if not residue or not taxed or abs(residue) > 0.01 * max(lines, 1):
        return
    largest = max(taxed, key=lambda row: abs(row.tax_amount))
    largest.tax_amount = rounded(rounded(largest.tax_amount, 2) + residue, 2)
    tax_total.tax_amount = rounded(sum(rounded(row.tax_amount, 2) for row in tax_total.tax_subtotal), 2)


def payable_rounding(inclusive: float, grand_total: float, rounding_adjustment: float, lines: int) -> float:
    """The XML's PayableRoundingAmount (BT-114): what takes its total with VAT to what the invoice charges (BR-CO-16).

    On some discounted bills ERPNext's grand total is a halala off its own net total plus VAT (taxes_and_totals'
    grand_total_diff; the ledger books it to the round-off account). The XML's total with VAT must be net plus VAT
    (BR-CO-15), so it said 96.01 payable on a bill of 96.00 (ZR-2536). That halala is stated as rounding, beside the
    invoice's own rounding to whole riyals. A return's amounts are negative and the XML's are not, so its rounding
    changes sign with them. A larger difference is not rounding, and is not hidden here.
    """
    grand_total, rounding_adjustment = grand_total or 0.0, rounding_adjustment or 0.0
    own = rounded(abs(grand_total + rounding_adjustment) - abs(grand_total), 2)
    residue = rounded(abs(grand_total) - rounded(inclusive, 2), 2)
    if abs(residue) > max(0.05, 0.01 * lines):
        return own
    return rounded(own + residue, 2)


def _get_amounts(tax_category: TaxCategoryByItems) -> frappe._dict:
    taxable_amount = 0
    tax_amount = 0
    total_discount = 0
    amounts = frappe._dict()
    for row in tax_category.items:
        taxable_amount += row.net_amount
        tax_amount += copysign(row.tax_amount, row.net_amount)  # below 0 beside a charge alone (`line_amounts`)
        total_discount += row.amount - row.net_amount
    amounts.taxable_amount = taxable_amount
    amounts.tax_amount = tax_amount
    # In some edge cases, such as invoices generated with precision higher than two digits, total_discount ends up
    # being `-0.0` after rounding to two-digit precision. As a temporary solution, we detect such cases, log a warning,
    # and correct the amount manually. Ideally, we should unify number handling over the invoice model since negative
    # values are prohibited except for the rounding amount.
    #
    # Note that `-0.0 == 0.0` is `True` in python, so we can't detect a negative zero with an equality check. We have
    # to check the sign.
    #
    # Also note that we do not blindly `abs` the value here to avoid hiding other bugs or unexpected scenarios that
    # could produce a negative total discount. We let them through to trigger a ZATCA validation error blocking
    # submission (if enabled) or a clear ZATCA rejection.
    if rounded(total_discount, 2) == 0.0 and copysign(1.0, total_discount) == -1.0:
        from ksa_compliance import logger

        logger.warn(f'Detected a negative discount ({total_discount}) processing {tax_category}')
        amounts.total_discount = 0.0
    else:
        amounts.total_discount = total_discount

    return amounts


# The invoice types whose document-level discount is reported with its reason (custom_zatca_discount_reason). A POS
# Invoice is reported itself (its shift's consolidated Sales Invoice is not), so it carries its own reason.
DISCOUNT_REASON_DOCTYPES = ('Sales Invoice', 'POS Invoice')


def create_allowance_charge(doc: SalesInvoice | PaymentEntry, tax_total: frappe._dict) -> list:
    allowance_charges = []
    discount_reason, discount_reason_code = None, None
    if doc.doctype in DISCOUNT_REASON_DOCTYPES and doc.discount_amount:
        # A document-level allowance always has a reason and its code (BR-33, BR-CO-21): the invoice's, or "Discount"
        # (95) when it has none or one ZATCA does not list, as an invoice line's allowance does.
        zatca_discount_reason = get_zatca_discount_reason_for_allowance(
            doc.get('custom_zatca_discount_reason'), f'{doc.doctype} {doc.get("name") or ""}'.strip()
        )
        discount_reason = zatca_discount_reason.name
        discount_reason_code = zatca_discount_reason.code

    for row in tax_total.tax_subtotal:
        if doc.doctype == 'Payment Entry':
            row.total_discount = 0
        allowance_charge = AllowanceCharge(
            tax_category=row.tax_category,
            charge_indicator='false',
            allowance_charge_reason=discount_reason,
            allowance_charge_reason_code=discount_reason_code,
            amount=row.total_discount,
        )
        allowance_charges.append(dataclass_to_frappe_dict(allowance_charge))
    return allowance_charges
