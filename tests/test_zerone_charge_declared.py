"""No bench needed: a delivery or a service charge, as the Phase 2 XML declares it (D-20261224-904).

ERPNext keeps such a charge in the taxes table, beside the VAT, and the XML stated the two as the VAT: 22.75 over a
breakdown of 11.25. ZATCA refuses that. The real output model runs here (`e_invoice_output_model.py`, `tax.py`,
`charges.py`, `tax_rows.py`) over a small stand-in for Frappe and ERPNext, with the standard library only. The sales
hold the figures that ERPNext 16.34.1 gives them, and each result is held to the sums of ZATCA's XML Implementation
Standard v1.2 (`rules`). The XML's own text, the papers and the refusal on a real site:
ksa_compliance/test_zerone_charge_declared.py.
"""

import importlib
import json
import logging
import re
import sys
import unittest
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tax_rows_cases import ACCOUNTS, DELIVERY, SERVICE, TOBACCO_BY_ITEMS, VAT, VAT_AMOUNT, VAT_ZERO, on, row

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'
ZERO = 'Zero rated goods || Export of goods'
NOT_SUBJECT = 'Services outside scope of tax / Not subject to VAT || {manual entry}'


def table(*rows):
    """A taxes table as ERPNext keeps it: each row with its place in it."""
    return [{**tax, 'idx': place} for place, tax in enumerate(rows, 1)]


def vat_over(place, amount, way='On Previous Row Total'):
    """The VAT on the goods and on every row down to a place, or on that one row alone."""
    return row('KSA VAT 15%', 'VAT 15% - C', amount, 15, charge_type=way, row_id=str(place))


def inside(tax):
    """A row that the items' prices hold."""
    return {**tax, 'included_in_print_rate': 1}


def of(tax, amount):
    """The same row at another amount."""
    return {**tax, 'tax_amount': amount, 'tax_amount_after_discount_amount': amount}


RETENTION = row('Retention 10%', 'Retention - C', -7.5, -10)
VAT_ZERO_ON_BOTH = {**vat_over(1, 0.0), 'rate': 0}
#: (the sale, its taxes, the charges that its XML adds to the goods before the VAT)
BEFORE_VAT = [
    ('VAT alone', [VAT], []),
    ('a delivery that the VAT leaves out', [VAT, DELIVERY], []),
    ('and above it', [DELIVERY, VAT], []),
    ('a delivery, and the VAT on both', [DELIVERY, vat_over(1, 12.75)], [DELIVERY]),
    ('two charges, and the VAT on all', [SERVICE, DELIVERY, vat_over(2, 13.88)], [SERVICE, DELIVERY]),
    ('two charges, and the VAT on the first', [SERVICE, DELIVERY, vat_over(1, 12.38)], [SERVICE]),
    ('a delivery below the VAT on a service charge', [SERVICE, vat_over(1, 12.38), DELIVERY], [SERVICE]),
    ('a VAT on the delivery alone', [SERVICE, DELIVERY, VAT, vat_over(2, 1.5, 'On Previous Row Amount')], [DELIVERY]),
    (
        'a delivery that is paid by the shop',
        [{**DELIVERY, 'tax_amount_after_discount_amount': 0.0}, vat_over(1, 11.25)],
        [],
    ),
    # A VAT of the delivery's own, typed as an amount: 1.50 of 10.00. 0.70 is not that
    ('a VAT that is typed for it', [VAT, DELIVERY, of(VAT_AMOUNT, 1.5)], [DELIVERY]),
    ("and above the goods'", [DELIVERY, of(VAT_AMOUNT, 1.5), VAT], [DELIVERY]),
    ('and for two charges', [VAT, DELIVERY, of(SERVICE, 4.0), of(VAT_AMOUNT, 2.1)], [DELIVERY, SERVICE]),
    ('a VAT that is typed for something else', [VAT, DELIVERY, of(VAT_AMOUNT, 0.7)], []),
    ('goods at 0%', [VAT_ZERO, DELIVERY], [DELIVERY]),
    ('goods at 0%, by a VAT that stands on both', [DELIVERY, VAT_ZERO_ON_BOTH], [DELIVERY]),
    # The VAT of a web shop's order is an amount: on what, it does not say
    ('an order whose VAT is an amount', [DELIVERY, VAT_AMOUNT], []),
    ('what is held back', [RETENTION, vat_over(1, 10.13)], []),
]
#: The sales templates: the ZATCA category of each and its rows
TEMPLATES = {
    'VAT 15%': ('Standard rate', [VAT]),
    'Exports': (ZERO, [VAT_ZERO]),
    'Restaurant': ('Standard rate', table(SERVICE, vat_over(1, 0.0))),
    'With a delivery': ('Standard rate', table(VAT, DELIVERY)),
    'A delivery alone': ('Standard rate', [DELIVERY]),
    'A service charge abroad': (ZERO, [SERVICE]),
}
#: The items' own templates: the ZATCA category, and the rate for each account («N/A»: the tax does not apply to the item)
ITEM_TEMPLATES = {
    'at 15%': ('Standard rate', {'VAT 15% - C': 15}),
    'at 0%': (ZERO, {'VAT 15% - C': 0}),
    'tobacco': ('Standard rate', {'التبغ - C': 100, 'VAT 15% - C': 15}),
    'a deposit': (NOT_SUBJECT, {'VAT 15% - C': 'N/A'}),
}


class Dict(dict):
    """A row, or what the model makes of it: its fields as attributes, None where it has none."""

    __getattr__ = dict.get

    def __setattr__(self, key, value):
        self[key] = value

    def precision(self, _field):
        return 2


class Doc(SimpleNamespace):
    """The invoice (a dict would hide its `items` behind dict.items)."""

    def __getattr__(self, key):
        return None

    def get(self, key, default=None):
        value = getattr(self, key)
        return default if value is None else value


class Refused(Exception):
    def __init__(self, message, title):
        super().__init__(message)
        self.title = title


def rounded(value, precision=0):
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP))


def flt(value, precision=None):
    value = float(value or 0)
    return value if precision is None else rounded(value, precision)


def goods(*lines, back=False):
    """The items: each one's amount before VAT, and its own tax template."""
    sign = -1 if back else 1
    rows = []
    for idx, (net, template) in enumerate(lines, 1):
        rows.append(
            Dict(
                name=f'I-{idx}',
                idx=idx,
                item_code=f'item {idx}',
                item_name=f'item {idx}',
                qty=sign,
                uom='Nos',
                rate=net,
                amount=sign * net,
                net_amount=sign * net,
                discount_amount=0.0,
                item_tax_template=template,
                item_tax_rate=json.dumps(ITEM_TEMPLATES[template][1] if template else {}),
            )
        )
    return rows


def sale(
    *taxes,
    lines=((30.0, None), (45.0, None)),
    back=False,
    doctype='Sales Invoice',
    template='VAT 15%',
    rate=1,
    prices=(),
    **over,
):
    """An invoice of 75.00 before its taxes, as ERPNext keeps it; `back` the credit note that gives it back; `prices`
    what each item is sold for where that holds rows of the table."""
    sign = -1 if back else 1
    items, details, rows = goods(*lines, back=back), [], []
    for item, price in zip(items, prices):
        item.update(rate=price, amount=sign * price)
    for tax in table(*taxes):
        amount = sign * tax['tax_amount_after_discount_amount']
        fields = ('tax_amount', 'tax_amount_after_discount_amount')
        base = {f'base_{field}': rounded(amount * rate, 2) for field in fields}
        tax = Dict(tax, name=f'T-{tax["idx"]}', **{field: amount for field in fields}, **base)
        rows.append(tax)
        # A tax row's part of each line (ERPNext's Item Wise Tax Detail): of an amount by the lines' own, else at the rate
        # of the line's template, and none where that says «N/A»
        parts = []
        for item in items:
            own = 0 if tax.charge_type == 'Actual' else json.loads(item.item_tax_rate).get(tax.account_head, tax.rate)
            if own != 'N/A':
                parts.append((item, own, abs(item.net_amount) * (1 if tax.charge_type == 'Actual' else own)))
        whole = sum(weight for _item, _own, weight in parts) or 1
        for item, own, weight in parts:
            part = rounded(amount * weight / whole, 2)
            details.append(Dict(item_row=item.name, tax_row=tax.name, rate=own, amount=part))
    total = rounded(sum(tax.tax_amount_after_discount_amount for tax in rows), 2)
    values = {
        'doctype': doctype,
        'name': 'SINV-2',
        'company': 'C',
        'currency': 'SAR' if rate == 1 else 'USD',
        'items': items,
        'taxes': rows,
        'item_wise_tax_details': details,
        'taxes_and_charges': template,
        'is_return': int(back),
        'return_against': 'SINV-1' if back else None,
        'net_total': sign * rounded(sum(net for net, _template in lines), 2),
        'total_taxes_and_charges': total,
        'base_total_taxes_and_charges': rounded(total * rate, 2),
        'grand_total': rounded(sign * sum(net for net, _template in lines) + total, 2),
        'rounding_adjustment': 0.0,
        'discount_amount': 0.0,
        'docstatus': 1,
    }
    return Doc(**{**values, **over})


def money_of(result):
    """The XML's figures, as the template rounds them."""
    invoice = result['invoice']
    names = (
        'line_extension_amount',
        'allowance_total_amount',
        'charges_total',
        'net_total',
        'total_taxes_and_charges',
        'grand_total',
        'payable_amount',
        'rounding_adjustment',
    )
    return Dict({name: rounded(invoice.get(name) or 0, 2) for name in names})


def rules(result):
    """The sums of the standard that a result breaks (v1.2, p. 38 to 46). `BR-S-09` is held to the halala."""
    invoice, money = result['invoice'], money_of(result)
    subtotals = invoice['tax_total'].tax_subtotal

    def of(entry):
        return entry.tax_category.zatca_tax_category_id.tax_category_code, entry.tax_category.percent

    broken = {
        'BR-CO-10': money.line_extension_amount - sum(rounded(line.amount, 2) for line in invoice['item_lines']),
        'BR-CO-11': money.allowance_total_amount
        - sum(rounded(entry.amount, 2) for entry in invoice['allowance_charge']),
        'BR-CO-12': money.charges_total - sum(entry.amount for entry in invoice['charges']),
        'BR-CO-13': money.net_total - money.line_extension_amount + money.allowance_total_amount - money.charges_total,
        'BR-CO-14': money.total_taxes_and_charges - sum(rounded(row.tax_amount, 2) for row in subtotals),
        'BR-CO-15': money.grand_total - money.net_total - money.total_taxes_and_charges,
        'BR-CO-16': money.payable_amount - money.grand_total - money.rounding_adjustment,
        'a category with no subtotal': len(
            {of(entry) for entry in invoice['charges']} - {of(row) for row in subtotals}
        ),
    }
    for subtotal in subtotals:
        lines = sum(line.amount for line in invoice['item_lines'] if of(line) == of(subtotal))
        off = sum(entry.amount for entry in invoice['allowance_charge'] if of(entry) == of(subtotal))
        added = sum(entry.amount for entry in invoice['charges'] if of(entry) == of(subtotal))
        code = f'BR-{of(subtotal)[0]}'
        taxable, tax = rounded(subtotal.taxable_amount, 2), rounded(subtotal.tax_amount, 2)
        broken[f'{code}-08'] = taxable - lines + off - added
        broken[f'{code}-09'] = tax - rounded(taxable * of(subtotal)[1] / 100, 2)
    return {rule: rounded(by, 2) for rule, by in broken.items() if abs(by) > 0.005}


def breakdown(result):
    """The VAT of each category: its code and rate, what it is taken of, and its amount."""
    found = []
    for subtotal in result['invoice']['tax_total'].tax_subtotal:
        category = subtotal.tax_category
        amounts = rounded(subtotal.taxable_amount, 2), rounded(subtotal.tax_amount, 2)
        found.append((category.zatca_tax_category_id.tax_category_code, category.percent, *amounts))
    return found


def entries(result):
    """The charges that the XML lists: code, name, amount, category and rate."""
    found = []
    for entry in result['invoice']['charges']:
        category = entry.tax_category
        found.append(
            (
                entry.allowance_charge_reason_code,
                entry.allowance_charge_reason,
                entry.amount,
                category.zatca_tax_category_id.tax_category_code,
                category.percent,
            )
        )
    return found


class ChargeCase(unittest.TestCase):
    def setUp(self):
        #: The sales that a credit note gives back, by their names; the signed XML of each invoice that has a ZATCA
        #: record; the companies that send to ZATCA (Phase 2)
        self.sold, self.signed, self.phase_2 = {'SINV-1': sale(VAT)}, {}, set()
        frappe, utils = ModuleType('frappe'), ModuleType('frappe.utils')
        frappe._dict, frappe._, frappe.utils = Dict, lambda text, *a, **k: text, utils
        frappe.local, frappe.ValidationError = SimpleNamespace(lang='en'), Refused
        frappe.whitelist = lambda *a, **k: lambda fn: fn
        frappe.throw = self.throw
        frappe.get_cached_value = lambda doctype, name, field: dict(zip(('account_type', 'root_type'), ACCOUNTS[name]))[
            field
        ]
        frappe.get_value, frappe.get_all = self.get_value, self.get_all
        frappe.get_doc = lambda doctype, name: self.sold[name]
        frappe.db = SimpleNamespace(
            get_value=self.get_value, exists=lambda doctype, filters: filters['sales_invoice'] in self.signed
        )
        utils.flt, utils.rounded, utils.strip = flt, rounded, str.strip
        utils.strip_html = lambda text: re.sub('<[^>]*>', '', text)
        utils.comma_and = lambda names, add_quotes=True: ' and '.join(names)
        utils.fmt_money = lambda amount, precision, currency: f'{amount:.{precision}f} {currency}'
        utils.get_date_str = utils.get_time = str
        modules = {'frappe': frappe, 'frappe.utils': utils}
        doctypes = 'ksa_compliance.ksa_compliance.doctype'
        for name, attr in (
            ('frappe.model.document', 'Document'),
            ('erpnext.accounts.doctype.sales_invoice.sales_invoice', 'SalesInvoice'),
            ('erpnext.accounts.doctype.payment_entry.payment_entry', 'PaymentEntry'),
            ('erpnext.setup.doctype.branch.branch', 'Branch'),
            ('erpnext.stock.doctype.item.item', 'Item'),
            (
                f'{doctypes}.sales_invoice_additional_fields.sales_invoice_additional_fields',
                'SalesInvoiceAdditionalFields',
            ),
            (f'{doctypes}.zatca_business_settings.zatca_business_settings', 'ZATCABusinessSettings'),
            (
                f'{doctypes}.zatca_return_against_reference.zatca_return_against_reference',
                'ZATCAReturnAgainstReference',
            ),
            (
                'ksa_compliance.output_models.prepayment_invoice.prepayment_invoice_factory',
                'prepayment_invoice_factory_create',
            ),
        ):
            parts = name.split('.')
            for depth in range(1, len(parts) + 1):
                path = '.'.join(parts[:depth])
                modules.setdefault(path, ModuleType(path))
                if depth > 1:
                    setattr(modules['.'.join(parts[: depth - 1])], parts[depth - 1], modules[path])
            setattr(modules[name], attr, type(attr, (), {}))
        for name in ('ksa_compliance', 'ksa_compliance.output_models', 'ksa_compliance.standard_doctypes'):
            package = modules.setdefault(name, ModuleType(name))
            package.__path__ = [str(PACKAGE.joinpath(*name.split('.')[1:]))]
        modules['ksa_compliance'].logger = logging.getLogger('zatca-test')
        patcher = mock.patch.dict(sys.modules, modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in [key for key in sys.modules if key.startswith('ksa_compliance.') and key not in modules]:
            del sys.modules[name]
        settings = modules[f'{doctypes}.zatca_business_settings.zatca_business_settings'].ZATCABusinessSettings
        settings.is_enabled_for_company = staticmethod(lambda company: company in self.phase_2)
        self.model = importlib.import_module('ksa_compliance.output_models.e_invoice_output_model')
        self.charges = importlib.import_module('ksa_compliance.output_models.charges')

    @staticmethod
    def throw(message, exc=None, title=None, *args, **kwargs):
        raise Refused(message, title)

    def get_value(self, doctype, filters, field='name'):
        if doctype == 'Sales Invoice Additional Fields':
            assert (filters['is_latest'], field) == (1, 'invoice_xml')
            return self.signed.get(filters['sales_invoice'])
        name = filters if isinstance(filters, str) else filters.get('name') or filters['parent']
        if doctype == 'Sales Taxes and Charges Template':
            return name
        if doctype == 'Tax Category':
            return TEMPLATES[name][0] if isinstance(field, str) else (TEMPLATES[name][0], None)
        category, rates = ITEM_TEMPLATES[name]
        if doctype == 'Item Tax Template':
            return category, None
        assert (doctype, field) == ('Item Tax Template Detail', 'tax_rate')
        _in, accounts = filters.get('tax_type', ('in', rates))
        return next((0 if rate == 'N/A' else rate for account, rate in rates.items() if account in accounts), None)

    def get_all(self, doctype, filters, **kwargs):
        assert (doctype, filters['parenttype']) == ('Sales Taxes and Charges', 'Sales Taxes and Charges Template')
        return [Dict(tax) for tax in TEMPLATES[filters['parent']][1]]

    def xml(self, doc):
        """What the template is given of an invoice."""
        self.sold[doc.name] = doc
        fields = Doc(
            doctype='Sales Invoice Additional Fields',
            invoice_doctype=doc.doctype,
            sales_invoice=doc.name,
            tax_currency='SAR',
            flags={'zatca_unit': Doc(enable_branch_configuration=0)},
        )
        parties = {
            name: lambda _self: None for name in ('get_business_settings_and_seller_details', 'get_buyer_details')
        }
        with mock.patch.multiple(self.model.Einvoice, **parties):
            return self.model.Einvoice(fields, 'Simplified').result


class TestDeclared(ChargeCase):
    def test_which_charges_go_before_the_vat(self):
        for name, taxes, charges in BEFORE_VAT:
            for back in (False, True):  # the sale, and the credit note that gives it back
                with self.subTest(name, back=back):
                    found = [tax.description for tax, _parts in self.charges._judged(sale(*taxes, back=back)).declared]
                    self.assertEqual(found, [tax['description'] for tax in charges])

    def test_a_taxed_delivery_is_a_charge_on_the_document(self):
        result = self.xml(sale(DELIVERY, vat_over(1, 12.75)))
        self.assertEqual(entries(result), [('DL', 'رسوم توصيل', 10.0, 'S', 15)])
        self.assertEqual(result['invoice']['charges'][0].charge_indicator, 'true')
        money = money_of(result)
        self.assertEqual((money.line_extension_amount, money.charges_total, money.net_total), (75.0, 10.0, 85.0))
        self.assertEqual(
            (money.total_taxes_and_charges, money.grand_total, money.payable_amount), (12.75, 97.75, 97.75)
        )
        # The lines keep the VAT of their own price: the charge's is in the document's totals
        self.assertEqual(
            [(line.tax_percent, line.tax_amount) for line in result['invoice']['item_lines']], [(15, 4.5), (15, 6.75)]
        )
        self.assertEqual(rules(result), {})

    def test_the_vat_in_riyals_leaves_the_charge_out_too(self):
        result = self.xml(sale(DELIVERY, vat_over(1, 12.75), rate=3.75))
        invoice = result['invoice']
        self.assertEqual((invoice['total_taxes_and_charges'], invoice['base_total_taxes_and_charges']), (12.75, 47.81))

    def test_a_service_charge_by_rate_is_no_vat_of_the_lines(self):
        result = self.xml(sale(SERVICE, DELIVERY, vat_over(2, 13.88), template='Restaurant'))
        self.assertEqual(entries(result), [('ADR', 'رسوم خدمة 10%', 7.5, 'S', 15), ('DL', 'رسوم توصيل', 10.0, 'S', 15)])
        self.assertEqual([line.tax_percent for line in result['invoice']['item_lines']], [15, 15])
        self.assertEqual(rules(result), {})

    def test_prices_that_hold_the_vat_or_the_charge_too(self):
        vat = vat_over(1, 12.38)
        for name, taxes, prices in (
            ('the VAT', (SERVICE, inside(vat)), (34.5, 51.75)),
            ('the VAT and the service', (inside(SERVICE), inside(vat)), (37.95, 56.93)),
            ('the service, not the VAT', (inside(SERVICE), vat), (33.0, 49.5)),
        ):
            for back in (False, True):
                with self.subTest(name, back=back):
                    result = self.xml(sale(*taxes, prices=prices, back=back))
                    self.assertEqual([line.amount for line in result['invoice']['item_lines']], [30.0, 45.0])
                    self.assertEqual(entries(result), [('ADR', 'رسوم خدمة 10%', 7.5, 'S', 15)])
                    self.assertEqual((money_of(result).payable_amount, rules(result)), (94.88, {}))

    def test_discounts_beside_prices_that_hold_a_charge(self):
        # 5.00 off the whole of 94.88, and the first item sold for 37.95 after 4.22 off its own price
        taxes = inside({**SERVICE, 'tax_amount_after_discount_amount': 7.11}), inside(vat_over(1, 11.72))
        doc = sale(
            *taxes,
            lines=((28.42, None), (42.63, None)),
            prices=(37.95, 56.93),
            net_total=71.05,
            grand_total=89.88,
            discount_amount=5.0,
        )
        for item, share in zip(doc.items, (1.58, 2.37)):
            item.distributed_discount_amount = share
        doc.items[0].update(discount_amount=4.22, discount_percentage=10.0)
        result = self.xml(doc)
        self.assertEqual([line.amount for line in result['invoice']['item_lines']], [30.0, 45.0])
        first = result['invoice']['item_lines'][0]
        self.assertEqual((first.discount_amount, first.base_amount), (3.34, 33.34))
        money = money_of(result)
        self.assertEqual((money.allowance_total_amount, money.charges_total, money.net_total), (3.95, 7.11, 78.16))
        self.assertEqual((money.payable_amount, rules(result)), (89.88, {}))

    def test_a_charge_with_a_vat_row_of_its_own(self):
        result = self.xml(sale(DELIVERY, VAT, vat_over(1, 1.5, 'On Previous Row Amount')))
        self.assertEqual(entries(result), [('DL', 'رسوم توصيل', 10.0, 'S', 15)])
        self.assertEqual([line.tax_percent for line in result['invoice']['item_lines']], [15, 15])
        self.assertEqual(rules(result), {})

    def test_beside_goods_at_0_a_charge_is_at_0(self):
        for name, taxes in {
            'the 0% row first': (VAT_ZERO, DELIVERY),
            'and on both': (DELIVERY, VAT_ZERO_ON_BOTH),
        }.items():
            with self.subTest(name):
                result = self.xml(sale(*taxes, template='Exports'))
                self.assertEqual(entries(result), [('DL', 'رسوم توصيل', 10.0, 'Z', 0)])
                self.assertEqual(rules(result), {})

    def test_a_line_that_the_vat_does_not_apply_to(self):
        # 30.00 of food and 45.00 of deposits for the plates: ERPNext keeps no VAT row for these
        doc = sale(DELIVERY, vat_over(1, 5.1), lines=((30.0, None), (45.0, 'a deposit')))
        result = self.xml(doc)
        self.assertEqual(entries(result), [('DL', 'رسوم توصيل', 4.0, 'S', 15), ('DL', 'رسوم توصيل', 6.0, 'O', 0)])
        self.assertEqual((money_of(result).payable_amount, rules(result)), (90.1, {}))
        self.signed = {'SINV-2': 'ChargeTotalAmount'}
        self.assertEqual(self.charges.declared_charges(doc).rates, {'I-1': 15, 'I-2': 0})

    def test_a_charge_on_goods_of_two_rates_is_split_as_erpnext_split_it(self):
        lines = ((30.0, 'at 15%'), (45.0, 'at 0%'))
        result = self.xml(sale(DELIVERY, vat_over(1, 5.1), lines=lines))
        self.assertEqual(entries(result), [('DL', 'رسوم توصيل', 4.0, 'S', 15), ('DL', 'رسوم توصيل', 6.0, 'Z', 0)])
        self.assertEqual(rules(result), {})
        # Thirds of a halala: the parts add up to the charge
        lines = ((25.0, 'at 15%'), (50.0, 'at 0%'))
        result = self.xml(sale(DELIVERY, vat_over(1, 4.25), lines=lines))
        self.assertEqual([amount for _code, _name, amount, _category, _rate in entries(result)], [3.33, 6.67])
        self.assertEqual(rules(result), {})
        # And two halves that both round up
        lines = ((37.5, 'at 15%'), (37.5, 'at 0%'))
        result = self.xml(sale({**DELIVERY, 'tax_amount_after_discount_amount': 10.01}, vat_over(1, 6.38), lines=lines))
        self.assertEqual([entry[2] for entry in entries(result)], [5.0, 5.01])
        self.assertEqual(rules(result), {})

    def test_an_invoice_from_before_the_row_wise_details_splits_by_the_goods(self):
        lines = ((30.0, 'at 15%'), (45.0, 'at 0%'))
        doc = sale(DELIVERY, vat_over(1, 5.1), lines=lines, item_wise_tax_details=[])
        self.assertEqual([entry[2] for entry in entries(self.xml(doc))], [4.0, 6.0])

    def test_a_line_too_small_for_a_part_of_the_charge(self):
        # 1.87 of 1,657.76 has 0.01 of the delivery, and no halala of VAT on it
        lines = ((1.87, 'at 15%'), (1655.89, 'at 0%'))
        own = vat_over(2, 0.0, 'On Previous Row Amount')
        result = self.xml(sale(of(VAT, 0.28), DELIVERY, own, lines=lines))
        self.assertEqual([entry[2:] for entry in entries(result)], [(0.01, 'S', 15), (9.99, 'Z', 0)])
        self.assertEqual((money_of(result).payable_amount, rules(result)), (1668.04, {}))

    def test_an_item_given_free_has_no_part_of_the_charge(self):
        # Its template says that no VAT applies to it: ERPNext keeps no detail of the VAT for it
        doc = sale(DELIVERY, vat_over(1, 12.75), lines=((75.0, None), (0.0, None)))
        doc.item_wise_tax_details = [
            row for row in doc.item_wise_tax_details if (row.item_row, row.tax_row) != ('I-2', 'T-2')
        ]
        result = self.xml(doc)
        self.assertEqual((entries(result), rules(result)), ([('DL', 'رسوم توصيل', 10.0, 'S', 15)], {}))

    def test_a_charge_with_a_vat_of_its_own_beside_goods_at_0(self):
        own = vat_over(2, 1.5, 'On Previous Row Amount')
        two_rates = ((30.0, 'at 15%'), (45.0, 'at 0%'))
        for name, taxes, over, expected in (
            (
                'goods at 0%',
                (VAT_ZERO, DELIVERY, own),
                {'template': 'Exports'},
                [('Z', 0, 75.0, 0.0), ('S', 15, 10.0, 1.5)],
            ),
            (
                'its VAT is typed',
                (VAT_ZERO, DELIVERY, of(VAT_AMOUNT, 1.5)),
                {'template': 'Exports'},
                [('Z', 0, 75.0, 0.0), ('S', 15, 10.0, 1.5)],
            ),
            (
                'goods of two rates, and its VAT on an account that their templates do not name',
                (of(VAT, 4.5), DELIVERY, on('المخرجات - C', own)),
                {'lines': two_rates},
                [('S', 15, 40.0, 6.0), ('Z', 0, 45.0, 0.0)],
            ),
        ):
            for back in (False, True):
                with self.subTest(name, back=back):
                    result = self.xml(sale(*taxes, back=back, **over))
                    self.assertEqual(entries(result), [('DL', 'رسوم توصيل', 10.0, 'S', 15)])
                    self.assertEqual((breakdown(result), rules(result)), (expected, {}))

    def test_goods_at_0_and_a_table_that_holds_a_charge_alone(self):
        for lines in (((30.0, None), (45.0, None)), ((30.0, 'at 0%'), (45.0, 'at 0%'))):
            result = self.xml(sale(SERVICE, lines=lines, template='A service charge abroad'))
            self.assertEqual(entries(result), [('ADR', 'رسوم خدمة 10%', 7.5, 'Z', 0)])
            self.assertEqual((breakdown(result), rules(result)), ([('Z', 0, 82.5, 0.0)], {}))

    def test_a_discount_larger_than_the_goods_comes_off_the_charge_too(self):
        # A delivery of 15.00 and its VAT are given free, then all of a bill: ERPNext's net total is below 0
        for price, off, net, vat, total in ((10.0, 17.25, -5.0, 1.5, 11.5), (100.0, 132.25, -15.0, 0.0, 0.0)):
            for sign in (1, -1):
                with self.subTest(total, sign=sign):
                    bill = {
                        'lines': ((net, None),),
                        'prices': (price,),
                        'discount_amount': sign * off,
                        'back': sign < 0,
                    }
                    result = self.xml(sale(of(DELIVERY, 15.0), vat_over(1, vat), **bill))
                    money = money_of(result)
                    self.assertEqual((money.allowance_total_amount, money.charges_total), (price - net, 15.0))
                    self.assertEqual((money.payable_amount, rules(result)), (total, {}))

    def test_what_a_discount_leaves_beside_goods_at_0_is_a_rounding(self):
        # 20.00 off 85.00: ERPNext takes it off as if the delivery had a VAT, and books 0.41 to the round-off account
        result = self.xml(
            sale(
                DELIVERY,
                vat_over(1, 0.0),
                lines=((21.84, 'at 0%'), (32.75, 'at 0%')),
                prices=(30.0, 45.0),
                grand_total=65.0,
                discount_amount=20.0,
            )
        )
        money = money_of(result)
        self.assertEqual((money.grand_total, money.rounding_adjustment, money.payable_amount), (64.59, 0.41, 65.0))
        self.assertEqual(rules(result), {})

    def test_the_goods_own_vat_row_says_whether_their_prices_hold_it(self):
        # The delivery's VAT stands first, and no price holds that
        for own in (vat_over(1, 1.5, 'On Previous Row Amount'), of(VAT_AMOUNT, 1.5)):
            taxes = DELIVERY, own, inside(of(VAT, 9.78))
            result = self.xml(sale(*taxes, lines=((26.09, None), (39.13, None)), prices=(30.0, 45.0)))
            self.assertEqual([line.amount for line in result['invoice']['item_lines']], [26.09, 39.13])
            self.assertEqual((money_of(result).payable_amount, rules(result)), (86.5, {}))

    def test_a_fee_by_the_items_own_templates_is_no_vat_rate(self):
        # Shisha of 50.00 with a fee of 100%, and 50.00 of food: the first rate of the shisha's template is the fee's
        taxes = of({**TOBACCO_BY_ITEMS, 'description': 'رسوم التبغ'}, 50.0), vat_over(1, 22.5)
        result = self.xml(sale(*taxes, lines=((50.0, 'tobacco'), (50.0, None))))
        self.assertEqual(entries(result), [('ADR', 'رسوم التبغ', 50.0, 'S', 15)])
        self.assertEqual((breakdown(result), rules(result)), ([('S', 15, 150.0, 22.5)], {}))

    def test_an_order_whose_vat_is_an_amount_with_the_rates_of_its_lines(self):
        for back in (False, True):
            order = sale(of(VAT_AMOUNT, 12.75), DELIVERY, back=back)
            for detail in order.item_wise_tax_details[:2]:
                detail.rate = 15
            result = self.xml(order)
            self.assertEqual(entries(result), [('DL', 'رسوم توصيل', 10.0, 'S', 15)])
            self.assertEqual((breakdown(result), rules(result)), ([('S', 15, 85.0, 12.75)], {}))

    def test_a_credit_note_declares_it_in_amounts_above_0(self):
        result = self.xml(sale(DELIVERY, vat_over(1, 12.75), back=True))
        self.assertEqual(entries(result), [('DL', 'رسوم توصيل', 10.0, 'S', 15)])
        self.assertEqual(money_of(result).payable_amount, 97.75)
        self.assertEqual(rules(result), {})

    def test_a_pos_invoice_declares_it(self):
        result = self.xml(sale(DELIVERY, vat_over(1, 12.75), doctype='POS Invoice'))
        self.assertEqual((entries(result)[0][2], rules(result)), (10.0, {}))

    def test_the_code_of_each_charge(self):
        for code, names in {
            'DL': ('رسوم توصيل', 'Home delivery', 'Courier'),
            'SAA': ('أجور الشحن', 'Shipping', 'FREIGHT'),
            'ADR': ('رسوم خدمة', 'Packing fee'),
        }.items():
            for name in names:
                with self.subTest(name):
                    result = self.xml(
                        sale({**DELIVERY, 'description': name, 'account_head': 'Sales - C'}, vat_over(1, 12.75))
                    )
                    self.assertEqual(entries(result)[0][:2], (code, name))

    def test_a_row_with_markup_or_no_description_has_a_plain_name(self):
        for description, name in (('<div>رسوم\n توصيل</div>', 'رسوم توصيل'), ('', 'Delivery - C')):
            with self.subTest(name):
                result = self.xml(sale({**DELIVERY, 'description': description}, vat_over(1, 12.75)))
                self.assertEqual(entries(result)[0][1], name)

    def test_the_rate_of_a_template_is_its_vat_s(self):
        # The first row of one is a service charge at 10%, the last of the other a delivery, which this sale left out
        for template, taxes in {'Restaurant': (SERVICE, vat_over(1, 12.38)), 'With a delivery': (VAT,)}.items():
            with self.subTest(template):
                result = self.xml(sale(*taxes, template=template))
                self.assertEqual(
                    [row.tax_category.percent for row in result['invoice']['tax_total'].tax_subtotal], [15]
                )

    def test_a_paper_has_what_the_signed_xml_states(self):
        taxes, declares = (SERVICE, DELIVERY, vat_over(2, 13.88)), '<cbc:ChargeTotalAmount currencyID="SAR">17.5<'
        self.signed = {'SINV-2': declares}
        for back in (False, True):
            with self.subTest(back=back):
                charges = self.charges.declared_charges(sale(*taxes, back=back, rate=3.75))
                self.assertEqual(
                    [(row.name, row.amount) for row in charges.rows], [('رسوم خدمة 10%', 7.5), ('رسوم توصيل', 10.0)]
                )
                self.assertEqual(
                    (charges.total, charges.base_total, charges.rates), (17.5, 65.63, {'I-1': 15, 'I-2': 15})
                )
        nothing = {'rows': [], 'total': 0.0, 'base_total': 0.0, 'rates': {}}
        for name, others in {
            'no charge': (VAT,),
            'without VAT': (VAT, DELIVERY),
            'a VAT by amount': (DELIVERY, VAT_AMOUNT),
        }.items():
            self.assertEqual(self.charges.declared_charges(sale(*others)), nothing, name)
        # Signed before this rule: its QR code holds the charge as VAT. And in Phase 1 there is no XML
        for signed in ({'SINV-2': '<cbc:TaxAmount currencyID="SAR">31.38<'}, {'SINV-2': None}, {}):
            self.signed = signed
            self.assertEqual(self.charges.declared_charges(sale(*taxes)), nothing)

    def test_a_draft_s_paper_is_the_one_it_will_have(self):
        draft = sale(DELIVERY, vat_over(1, 12.75), docstatus=0)
        self.assertEqual(self.charges.declared_charges(draft).rows, [])
        self.phase_2 = {'C'}
        self.assertEqual(self.charges.declared_charges(draft).total, 10)
        # A till asks before its sale is saved, when no row has a name yet
        cart = sale(SERVICE, vat_over(1, 12.38), docstatus=0, name=None, item_wise_tax_details=[])
        for line in cart.taxes + cart.items:
            line.name = None
        self.assertEqual(
            [(fee.name, fee.amount) for fee in self.charges.declared_charges(cart).rows], [('رسوم خدمة 10%', 7.5)]
        )
        # And before it has a line, with the charges of the shop's own template
        for taxes in ((DELIVERY, vat_over(1, 1.5)), (DELIVERY, VAT), (DELIVERY, VAT_AMOUNT), (DELIVERY,)):
            empty = sale(*taxes, lines=(), docstatus=0, name=None)
            self.assertEqual(self.charges.declared_charges(empty).rows, [])


class TestAsBefore(ChargeCase):
    def test_a_sale_without_a_charge(self):
        result = self.xml(sale(VAT))
        self.assertEqual((result['invoice']['charges'], result['invoice']['charges_total']), ([], 0.0))
        self.assertEqual(rules(result), {})
        money = money_of(result)
        self.assertEqual((money.net_total, money.total_taxes_and_charges, money.payable_amount), (75.0, 11.25, 86.25))

    def test_an_order_whose_vat_is_an_amount(self):
        # On what the VAT is, the order does not say, so no charge is told from it
        result = self.xml(sale(DELIVERY, VAT_AMOUNT))
        self.assertEqual(entries(result), [])
        self.assertEqual(money_of(result).total_taxes_and_charges, 21.25)

    def test_a_credit_note_of_a_sale_from_before_states_what_the_sale_did(self):
        # The sale stated its service charge as VAT, on the lines too (25%): so does the note, and nothing stops it
        for tax, percent, total in ((SERVICE, 25, 18.75), (DELIVERY, 15, 21.25), (RETENTION, 5, 3.75)):
            with self.subTest(tax['description']):
                self.sold['SINV-1'] = sale(VAT, tax)
                result = self.xml(sale(VAT, tax, back=True))
                self.assertEqual(entries(result), [])
                self.assertEqual([line.tax_percent for line in result['invoice']['item_lines']], [percent, percent])
                self.assertEqual(money_of(result).total_taxes_and_charges, total)

    def test_a_credit_note_against_several_sales(self):
        self.sold = {'SINV-7': sale(VAT), 'SINV-8': sale(VAT, DELIVERY)}
        more = [Dict(sales_invoice='SINV-8')]
        for against in ('SINV-7', None):
            note = sale(
                VAT, DELIVERY, back=True, return_against=against, custom_return_against_additional_references=more
            )
            self.assertEqual(entries(self.xml(note)), [])

    def test_a_credit_note_of_a_sale_without_vat(self):
        self.sold['SINV-1'] = sale(DELIVERY)
        self.assertEqual(entries(self.xml(sale(DELIVERY, back=True))), [])

    def test_goods_whose_table_has_no_vat_for_them(self):
        # The delivery's alone: ZATCA goes on refusing the sale, for the goods
        result = self.xml(sale(DELIVERY, vat_over(1, 1.5, 'On Previous Row Amount')))
        self.assertEqual((entries(result), rules(result)['BR-CO-14']), ([], 11.5))

    def test_a_total_that_no_rounding_explains(self):
        result = self.xml(sale(VAT_ZERO, template='Exports', grand_total=75.41))
        self.assertEqual(money_of(result).payable_amount, 75.0)

    def test_a_prepayment_s_rows_are_its_vat(self):
        payment = Doc(doctype='Payment Entry', taxes=[Dict(SERVICE, name='T-1', idx=1), Dict(VAT, name='T-2', idx=2)])
        self.assertEqual(self.charges.vat_of_the_goods(payment), payment.taxes)
        self.assertEqual(self.charges.vat_accounts(payment), [])


class TestRefused(ChargeCase):
    def refusal(self, *taxes, **over):
        with self.assertRaises(Refused) as refused:
            self.xml(sale(*taxes, **over))
        return refused.exception

    def test_a_charge_without_vat(self):
        for name, taxes in {
            'below the VAT': (VAT, DELIVERY),
            'above it': (DELIVERY, VAT),
            'and no VAT row': (DELIVERY,),
            'and a VAT typed for something else': (VAT, DELIVERY, of(VAT_AMOUNT, 0.7)),
        }.items():
            with self.subTest(name):
                refusal = self.refusal(*taxes)
                self.assertEqual(refusal.title, 'Invoice not submitted')
                self.assertEqual(
                    str(refusal),
                    'The taxes table holds «رسوم توصيل» without VAT, and the authority refuses such an invoice. '
                    'Remove it from the table and add it to the items as a service, then submit the invoice.',
                )

    def test_it_names_the_charges_without_vat_alone(self):
        self.assertIn('holds «رسوم توصيل» without', str(self.refusal(SERVICE, vat_over(1, 12.38), DELIVERY)))
        self.assertIn('holds «رسوم توصيل» and «رسوم خدمة 10%» without', str(self.refusal(VAT, DELIVERY, SERVICE)))

    def test_goods_of_two_rates_beside_a_charge_without_vat(self):
        self.refusal(VAT, DELIVERY, lines=((30.0, 'at 15%'), (45.0, 'at 0%')))

    def test_a_table_that_holds_a_charge_alone(self):
        self.refusal(DELIVERY, template='A delivery alone')

    def test_an_order_whose_vat_is_on_its_goods_alone(self):
        order = sale(VAT_AMOUNT, DELIVERY)
        for detail in order.item_wise_tax_details[:2]:
            detail.rate = 15
        with self.assertRaises(Refused):
            self.xml(order)

    def test_a_row_that_takes_money_off(self):
        for taxes in ((VAT, RETENTION), (RETENTION, vat_over(1, 10.13))):
            refusal = self.refusal(*taxes)
            self.assertEqual(
                str(refusal),
                '«Retention 10%» in the taxes table takes 7.50 SAR off the invoice, and an e-invoice has no '
                'place for that. Remove the row, and if it is a discount enter it as one, then submit the invoice.',
            )

    def test_a_credit_note_with_a_charge_that_its_sale_did_not_hold(self):
        self.refusal(VAT, DELIVERY, back=True)
        # What a shop keeps back of the refund
        kept = row('رسوم إعادة', 'Sales - C', -10.0)
        self.assertIn('takes 10.00 SAR off', str(self.refusal(VAT, kept, back=True)))
        self.refusal(VAT, DELIVERY, back=True, return_against=None)
        # Nor one that gives a delivery back without the VAT that its sale had on it
        self.sold['SINV-1'] = sale(DELIVERY, vat_over(1, 12.75))
        self.refusal(VAT, DELIVERY, back=True)

    def test_an_invoice_that_is_already_submitted_needs_a_credit_note(self):
        # «Fix Rejection» makes the XML again of a sale that ZATCA refused
        self.signed = {'SINV-2': '<Invoice/>'}
        refusal = self.refusal(VAT, DELIVERY)
        self.assertEqual(refusal.title, 'Invoice not sent again')
        self.assertTrue(str(refusal).endswith('issue a credit note for it, then a new invoice without that row.'))


class TestTheTemplates(unittest.TestCase):
    """What the XML and the app's own Phase 2 papers take from the model; the site test renders them."""

    xml = (PACKAGE / 'templates' / 'e_invoice.xml').read_text(encoding='utf-8')

    def test_a_charge_is_listed_after_the_allowances_with_its_own_indicator_and_name(self):
        loop = self.xml.split('{% for allowance_charge in invoice.allowance_charge + (invoice.charges or []) %}')[1]
        entry = loop.split('</cac:AllowanceCharge>')[0]
        self.assertIn('<cbc:ChargeIndicator>{{ allowance_charge.charge_indicator }}</cbc:ChargeIndicator>', entry)
        self.assertIn('{{ allowance_charge.allowance_charge_reason | escape }}', entry)

    def test_their_total_stands_where_the_schema_has_it_and_only_with_a_charge(self):
        totals = self.xml.split('<cac:LegalMonetaryTotal>')[1].split('</cac:LegalMonetaryTotal>')[0]
        order = re.findall(r'<cbc:(\w+)', totals)
        self.assertEqual(order[3:6], ['AllowanceTotalAmount', 'ChargeTotalAmount', 'PrepaidAmount'])
        self.assertRegex(totals, r'\{% if invoice\.charges_total %\}\s*<cbc:ChargeTotalAmount')

    def test_the_papers_print_the_charges_before_the_vat(self):
        for name in ('zatca_phase_2_print_format', 'zatca_phase_2_print_format___pos_invoice'):
            with self.subTest(name):
                paper = PACKAGE / 'ksa_compliance' / 'print_format' / name / f'{name}.json'
                html = json.loads(paper.read_text(encoding='utf-8'))['html']
                order = (
                    '{% for charge in charges.rows %}',
                    'doc.net_total * (-1 if doc.is_return else 1) + charges.total',
                    '(doc.total_taxes_and_charges | abs) - charges.total',
                )
                self.assertEqual(sorted(map(html.index, order)), list(map(html.index, order)))
                self.assertEqual(html.count('total_taxes_and_charges'), 1)
        hooks = (PACKAGE / 'hooks.py').read_text(encoding='utf-8')
        self.assertEqual(
            hooks.count("'ksa_compliance.output_models.charges.declared_charges'"), 2, 'here, and zerone_print'
        )


if __name__ == '__main__':
    unittest.main()
