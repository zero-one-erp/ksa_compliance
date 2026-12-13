"""Each invoice line's VAT in the Phase 2 XML is its own line's, never the first line of the same item.

ERPNext's regional per-item copy (`update_itemised_tax_data`, keyed by item code) gives every line of an item the
rate of that item's first line. A bill with one item on a 15% line and two 0% lines (30.03 + 7.77 + 6.66, VAT
included) then had its 0% lines divided by 1.15 in the XML: TaxExclusiveAmount 38.66 and TaxInclusiveAmount 42.58
for a bill of 40.54 and 44.46 (bench, 13 Dec 2026). The XML now reads each line's rate from ERPNext's row-wise
Item Wise Tax Detail (one row per line and tax row), so BR-CO-13/BR-CO-15 hold and each subtotal sums its own lines.

Pure: no site, no database. The invoice is a plain record; the two template lookups are stubbed.
"""

from unittest import TestCase, mock

import frappe
from frappe.utils import flt

# The output model and the additional fields import each other: load the doctype first, as Frappe does.
from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields import (  # noqa: F401
    sales_invoice_additional_fields,
)
from ksa_compliance.output_models.e_invoice_output_model import Einvoice
from ksa_compliance.output_models.models import ZatcaTaxCategory
from ksa_compliance.output_models.tax import create_tax_categories, create_tax_total, reconcile_tax_total

VAT = 'VAT 15% - Z'
TEMPLATES = {'VAT 15': ('S', 15.0), 'Zero rated': ('Z', 0.0)}


class Row(frappe._dict):
    """An invoice item row as ERPNext gives it: currency fields at two decimals."""

    def precision(self, _fieldname):
        return 2


class Invoice:
    """The invoice as a plain record (a dict would hide its `items` behind dict.items)."""

    def __init__(self, **fields):
        self.__dict__.update(fields)

    def get(self, fieldname, default=None):
        return self.__dict__.get(fieldname, default)


def bill(lines, included=True, is_return=False, copy=True, details=True):
    """An invoice of `lines` (item code, amount, template), as ERPNext saves it.

    `amount` is the line's price (with VAT when `included`). The row-wise detail is ERPNext's own: the line's template
    rate. The regional copy (`tax_rate`, `tax_amount` on the row) is what ERPNext's per-item hook stores: the rate of
    the item's FIRST line on every line of that item.
    """
    sign = -1 if is_return else 1
    items, details_rows, first_rate = [], [], {}
    for idx, (item_code, amount, template) in enumerate(lines, start=1):
        rate = TEMPLATES[template][1]
        net = flt(amount / (1 + rate / 100), 2) if included else amount
        first_rate.setdefault(item_code, rate)
        copied = first_rate[item_code]
        items.append(
            Row(
                name=f'row{idx}',
                idx=idx,
                item_code=item_code,
                item_name=item_code,
                uom='Nos',
                qty=sign * 1.0,
                rate=sign * amount,
                amount=sign * amount,
                net_amount=sign * net,
                discount_amount=0.0,
                discount_percentage=0.0,
                item_tax_template=template,
                tax_rate=copied if copy else None,
                tax_amount=sign * flt(net * copied / 100, 2) if copy else None,
            )
        )
        details_rows.append(
            frappe._dict(
                item_row=f'row{idx}',
                tax_row='tax1',
                rate=rate,
                amount=sign * flt(net * rate / 100, 2),
                taxable_amount=sign * net,
            )
        )
    tax = sum(flt(abs(row.net_amount) * TEMPLATES[row.item_tax_template][1] / 100, 2) for row in items)
    net_total = sum(abs(row.net_amount) for row in items)
    return Invoice(
        doctype='Sales Invoice',
        name='SINV-TEST',
        is_return=is_return,
        items=items,
        taxes_and_charges='VAT 15 Template',
        discount_amount=0.0,
        taxes=[
            frappe._dict(
                name='tax1',
                idx=1,
                account_head=VAT,
                charge_type='On Net Total',
                rate=15.0,
                included_in_print_rate=int(included),
            )
        ],
        item_wise_tax_details=details_rows if details else [],
        net_total=sign * round(net_total, 2),
        total_taxes_and_charges=sign * round(tax, 2),
        grand_total=sign * round(net_total + tax, 2),
    )


def template_rate(doctype, filters, fieldname, *args, **kwargs):
    if doctype == 'Item Tax Template Detail':
        return TEMPLATES[filters['parent']][1]
    raise AssertionError(f'unexpected lookup {doctype} {filters} {fieldname}')


def template_category(tax_category_id=None, item_tax_template_id=None):
    code = TEMPLATES[item_tax_template_id][0]
    return ZatcaTaxCategory(code, None if code == 'S' else 'VATEX-SA-32', None)


def xml_amounts(doc):
    """The XML's line items and totals, computed as Einvoice.get_e_invoice_details computes them."""
    included = doc.taxes[0].included_in_print_rate
    lines = []
    Einvoice.__new__(Einvoice).append_to_item_lines(lines, included, doc)
    with (
        mock.patch.object(frappe, 'db', mock.Mock(get_value=template_rate)),
        mock.patch('ksa_compliance.output_models.tax.map_tax_category', template_category),
    ):
        categories = create_tax_categories(doc, lines, included)
    total = create_tax_total(categories)
    reconcile_tax_total(total, abs(doc.total_taxes_and_charges), len(lines))
    exclusive = round(sum(line.amount for line in lines), 2)
    subtotals = {
        row.tax_category.zatca_tax_category_id.tax_category_code: (
            round(row.taxable_amount, 2),
            round(row.tax_amount, 2),
        )
        for row in total.tax_subtotal
    }
    inclusive = round(exclusive + abs(doc.total_taxes_and_charges), 2)
    return frappe._dict(
        lines=lines, exclusive=exclusive, inclusive=inclusive, subtotals=subtotals, tax_total=round(total.tax_amount, 2)
    )


# The bench bill: one item, a 15% line and two 0% lines, VAT included. Net 26.11 + 7.77 + 6.66 = 40.54, VAT 3.92.
BENCH = [('ITEM-A', 30.03, 'VAT 15'), ('ITEM-A', 7.77, 'Zero rated'), ('ITEM-A', 6.66, 'Zero rated')]


class TestEachLineItsOwnTax(TestCase):
    def assert_the_xml_is_the_bill(self, doc, xml):
        self.assertEqual(xml.exclusive, abs(doc.net_total), 'TaxExclusiveAmount = the bill net (BR-CO-13)')
        self.assertEqual(xml.inclusive, abs(doc.grand_total), 'TaxInclusiveAmount = the bill (BR-CO-15)')
        self.assertEqual(xml.tax_total, round(sum(tax for _, tax in xml.subtotals.values()), 2), 'BR-CO-14')
        for line in xml.lines:  # BR-KSA-50: a line's VAT is its net times its own rate
            self.assertAlmostEqual(line.tax_amount, line.amount * line.tax_percent / 100, delta=0.011)

    def test_the_bench_bill_states_what_it_charges(self):
        doc = bill(BENCH)
        xml = xml_amounts(doc)
        self.assertEqual([line.tax_percent for line in xml.lines], [15.0, 0.0, 0.0])
        self.assertEqual([line.amount for line in xml.lines], [26.11, 7.77, 6.66])
        self.assertEqual([line.tax_amount for line in xml.lines], [3.92, 0.0, 0.0])
        self.assertEqual((xml.exclusive, xml.inclusive), (40.54, 44.46))  # it said 38.66 and 42.58
        self.assertEqual(xml.subtotals, {'S': (26.11, 3.92), 'Z': (14.43, 0.0)})
        self.assert_the_xml_is_the_bill(doc, xml)

    def test_prices_without_vat_each_subtotal_sums_its_own_lines(self):
        doc = bill(
            [('ITEM-A', 26.11, 'VAT 15'), ('ITEM-A', 7.77, 'Zero rated'), ('ITEM-A', 6.66, 'Zero rated')],
            included=False,
        )
        xml = xml_amounts(doc)
        self.assertEqual([line.tax_amount for line in xml.lines], [3.92, 0.0, 0.0])  # it said 3.92, 1.17, 1.00
        self.assertEqual(xml.subtotals, {'S': (26.11, 3.92), 'Z': (14.43, 0.0)})
        self.assert_the_xml_is_the_bill(doc, xml)

    def test_the_zero_line_first_does_not_zero_the_taxed_line(self):
        doc = bill(list(reversed(BENCH)))
        xml = xml_amounts(doc)
        self.assertEqual([line.tax_percent for line in xml.lines], [0.0, 0.0, 15.0])
        self.assert_the_xml_is_the_bill(doc, xml)

    def test_a_credit_note_of_the_bench_bill(self):
        doc = bill(BENCH, is_return=True)
        xml = xml_amounts(doc)
        self.assertEqual([line.amount for line in xml.lines], [26.11, 7.77, 6.66])
        self.assertEqual(xml.subtotals, {'S': (26.11, 3.92), 'Z': (14.43, 0.0)})
        self.assert_the_xml_is_the_bill(doc, xml)


class TestWhereTheCopyWasRightNothingChanges(TestCase):
    """Where every line of an item has one rate the per-item copy was right: the lines are exactly what it gave."""

    def assert_same_as_the_copy(self, lines, included=True):
        row_wise = xml_amounts(bill(lines, included=included))
        copy_only = xml_amounts(bill(lines, included=included, details=False))  # no row-wise detail: the copy
        self.assertEqual(row_wise.lines, copy_only.lines)
        self.assertEqual(row_wise.subtotals, copy_only.subtotals)
        TestEachLineItsOwnTax.assert_the_xml_is_the_bill(self, bill(lines, included=included), row_wise)
        return row_wise

    def test_one_category_one_item_on_two_lines(self):
        xml = self.assert_same_as_the_copy([('ITEM-A', 32.0, 'VAT 15'), ('ITEM-A', 12.0, 'VAT 15')])
        self.assertEqual(list(xml.subtotals), ['S'])

    def test_two_items_each_under_its_own_category(self):
        xml = self.assert_same_as_the_copy([('ITEM-A', 30.03, 'VAT 15'), ('ITEM-B', 7.77, 'Zero rated')])
        self.assertEqual(xml.subtotals, {'S': (26.11, 3.92), 'Z': (7.77, 0.0)})

    def test_two_items_prices_without_vat(self):
        self.assert_same_as_the_copy([('ITEM-A', 26.11, 'VAT 15'), ('ITEM-B', 7.77, 'Zero rated')], included=False)

    def test_an_invoice_without_row_wise_detail_keeps_the_copy(self):
        doc = bill(BENCH, details=False)
        lines = []
        Einvoice.__new__(Einvoice).append_to_item_lines(lines, 1, doc)
        self.assertEqual([line.tax_percent for line in lines], [15.0, 15.0, 15.0])
