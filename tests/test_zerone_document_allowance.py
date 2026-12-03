"""No bench needed: a document-level discount's AllowanceCharge, as ksa_compliance's own tax.py builds it.

The real ``output_models/tax.py``, ``models.py``, ``service.py``, ``invoice.py`` and
``standard_doctypes/tax_category.py`` run over a small stand-in for Frappe and ERPNext (the standard library only).
The invoice lines are given as ERPNext writes them after a whole-bill discount, so what is checked is what this
module computes from them: each VAT category's allowance to the halala, its taxable amount and VAT, and the reason
and code every allowance carries. Rules: BR-33 (a document-level allowance has a reason or a reason code), BR-CO-21
(the reason and its code agree), BR-32 (it has a VAT category), BR-S-08 / BR-Z-08 (a category's taxable amount is
its lines' amounts less its allowances), BR-S-09 (its VAT is taxable x rate), BR-Z-09 (a zero-rated category's VAT
is 0), BR-DEC-01 (two decimals). Whether ZATCA accepts the whole XML is proven only by a ZATCA Sandbox submission.
"""
from decimal import ROUND_HALF_UP, Decimal
import importlib
import logging
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest import mock

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'
#: ksa_compliance's own Arabic for some reasons (translations/ar.csv).
ARABIC = {'Discount': 'خصم', 'Special rebate': 'خصم خاص', 'New outlet discount': 'خصم منفذ جديد'}


class Dict(dict):
    __getattr__ = dict.get

    def __setattr__(self, key, value):
        self[key] = value


def rounded(value, precision=0):
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP))


def load(lang='en'):
    """ksa_compliance's tax module, imported afresh in a site whose language is ``lang``."""
    frappe = ModuleType('frappe')
    frappe._dict = Dict
    frappe.local = SimpleNamespace(lang=lang)
    frappe._ = lambda text, *a, **k: ARABIC.get(text, text) if frappe.local.lang == 'ar' else text
    frappe.whitelist = lambda *a, **k: (lambda fn: fn)
    frappe.ValidationError = type('ValidationError', (Exception,), {})
    utils = ModuleType('frappe.utils')
    utils.rounded = rounded
    utils.flt = lambda value, precision=None: float(value or 0)
    frappe.utils = utils
    modules = {'frappe': frappe, 'frappe.utils': utils}
    for name, attrs in (
        ('erpnext.accounts.doctype.sales_invoice.sales_invoice', {'SalesInvoice': type('SalesInvoice', (), {})}),
        ('erpnext.accounts.doctype.payment_entry.payment_entry', {'PaymentEntry': type('PaymentEntry', (), {})}),
        ('erpnext.stock.doctype.item.item', {'Item': type('Item', (), {})}),
    ):
        parts = name.split('.')
        for depth in range(1, len(parts)):
            modules.setdefault('.'.join(parts[:depth]), ModuleType('.'.join(parts[:depth])))
        module = ModuleType(name)
        module.__dict__.update(attrs)
        modules[name] = module
    for name, path in (('ksa_compliance', PACKAGE), ('ksa_compliance.output_models', PACKAGE / 'output_models'),
                       ('ksa_compliance.standard_doctypes', PACKAGE / 'standard_doctypes')):
        package = ModuleType(name)
        package.__path__ = [str(path)]
        package.logger = logging.getLogger('zatca-test')
        modules[name] = package
    patcher = mock.patch.dict(sys.modules, modules)
    patcher.start()
    for name in [key for key in sys.modules if key.startswith('ksa_compliance.') and key not in modules]:
        del sys.modules[name]
    tax = importlib.import_module('ksa_compliance.output_models.tax')
    return tax, importlib.import_module('ksa_compliance.invoice'), frappe, patcher


class Base(unittest.TestCase):
    lang = 'en'

    def setUp(self):
        self.tax, self.invoice, self.frappe, patcher = load(self.lang)
        self.addCleanup(patcher.stop)
        models = importlib.import_module('ksa_compliance.output_models.models')
        self.models = models

    def category(self, code, percent):
        models = self.models
        return models.TaxCategory(zatca_tax_category_id=models.ZatcaTaxCategory(tax_category_code=code),
                                  percent=percent, tax_scheme_id='VAT')

    def line(self, amount, net_amount, tax_amount):
        """A line as the e-invoice model gives it: its amount after its own discount, its net after the bill's."""
        return Dict(amount=amount, net_amount=net_amount, tax_amount=tax_amount)

    def tax_total(self, groups):
        categories = {f'{code}{percent}': self.models.TaxCategoryByItems(tax_category=self.category(code, percent),
                                                                         items=lines)
                      for code, percent, lines in groups}
        return self.tax.create_tax_total(categories)

    def doc(self, doctype='POS Invoice', discount_amount=10.33, **values):
        return Dict(doctype=doctype, discount_amount=discount_amount, **values)

    def allowances(self, doc, total):
        return [(row.tax_category.zatca_tax_category_id.tax_category_code, rounded(row.amount, 2),
                 row.allowance_charge_reason, row.allowance_charge_reason_code)
                for row in self.tax.create_allowance_charge(doc, total)]


class TestDocumentAllowance(Base):
    # A POS Invoice: 33.33 and 19.99 at 15%, 50.00 zero-rated, 10% off the bill on the net total (10.33). ERPNext
    # shares it out by net amount, each share rounded, the last line taking what is left: 3.33, 2.00, 5.00.
    MIXED = (('S', 15.0, [(33.33, 30.00, 4.50), (19.99, 17.99, 2.70)]), ('Z', 0.0, [(50.00, 45.00, 0.0)]))

    def mixed(self):
        groups = [(code, percent, [self.line(*row) for row in rows]) for code, percent, rows in self.MIXED]
        return self.tax_total(groups)

    def test_a_pos_invoice_s_bill_discount_carries_its_reason_and_code(self):
        # BR-33, BR-CO-21, BR-32: each VAT category's allowance has the invoice's reason and its code.
        doc = self.doc(custom_zatca_discount_reason='New outlet discount')
        self.assertEqual(self.allowances(doc, self.mixed()),
                         [('S', 5.33, 'New outlet discount', 66), ('Z', 5.0, 'New outlet discount', 66)])

    def test_a_sales_invoice_s_is_unchanged(self):
        doc = self.doc('Sales Invoice', custom_zatca_discount_reason='Special rebate')
        self.assertEqual(self.allowances(doc, self.mixed()),
                         [('S', 5.33, 'Special rebate', 100), ('Z', 5.0, 'Special rebate', 100)])

    def test_with_no_reason_set_it_is_reported_as_discount(self):
        # BR-33: never an allowance without a reason. A site without the POS Invoice field, or an empty value.
        for doctype in ('POS Invoice', 'Sales Invoice'):
            for doc in (self.doc(doctype), self.doc(doctype, custom_zatca_discount_reason='')):
                with self.subTest(doctype=doctype, reason=doc.custom_zatca_discount_reason):
                    self.assertEqual([row[2:] for row in self.allowances(doc, self.mixed())],
                                     [('Discount', 95), ('Discount', 95)])

    def test_an_unknown_reason_is_reported_as_discount_and_logged(self):
        # BR-33, BR-CO-21: never an allowance without a reason. Free text, a stale or foreign name: "Discount" (95).
        for doctype in ('POS Invoice', 'Sales Invoice'):
            for reason in ('x', 'Not a reason', 'خصم لا يعرفه'):
                with self.subTest(doctype=doctype, reason=reason):
                    doc = self.doc(doctype, custom_zatca_discount_reason=reason, name='ACC-PSINV-0007')
                    with self.assertLogs('zatca-test', 'WARNING') as logged:
                        rows = self.allowances(doc, self.mixed())
                    self.assertEqual(rows, [('S', 5.33, 'Discount', 95), ('Z', 5.0, 'Discount', 95)])
                    self.assertEqual(len(logged.output), 1)
                    self.assertIn(repr(reason), logged.output[0])
                    self.assertIn(f'{doctype} ACC-PSINV-0007', logged.output[0])

    def test_a_listed_reason_is_not_logged(self):
        with self.assertNoLogs('zatca-test', 'WARNING'):
            self.allowances(self.doc(custom_zatca_discount_reason='Special rebate'), self.mixed())
            self.allowances(self.doc(), self.mixed())

    def test_a_line_s_allowance_takes_the_same_reason(self):
        # BR-42, BR-CO-23: an invoice line's allowance, as the e-invoice model asks for it.
        def lookup(*args):
            found = self.invoice.get_zatca_discount_reason_for_allowance(*args)
            return found.name, found.code

        self.assertEqual(lookup('Special rebate', 'SINV-1 row 1'), ('Special rebate', 100))
        self.assertEqual(lookup(None), ('Discount', 95))
        with self.assertLogs('zatca-test', 'WARNING'):
            self.assertEqual(lookup('x', 'SINV-1 row 1'), ('Discount', 95))
        source = (PACKAGE / 'output_models' / 'e_invoice_output_model.py').read_text()
        self.assertIn('get_zatca_discount_reason_for_allowance(', source)
        self.assertNotIn('get_zatca_discount_reason_by_name(', source)

    def test_no_bill_discount_and_a_payment_entry_carry_no_reason(self):
        self.assertEqual([row[2:] for row in self.allowances(self.doc(discount_amount=0), self.mixed())],
                         [(None, None), (None, None)])
        rows = self.tax.create_allowance_charge(self.doc('Payment Entry'), self.mixed())
        self.assertEqual([(row.amount, row.allowance_charge_reason) for row in rows], [(0, None), (0, None)])

    def test_mixed_rate_amounts_to_the_halala_and_the_vat_recomputed(self):
        total = self.mixed()
        by_code = {row.tax_category.zatca_tax_category_id.tax_category_code: row for row in total.tax_subtotal}
        standard, zero = by_code['S'], by_code['Z']
        # BR-S-08 / BR-Z-08: a category's taxable amount is its lines' amounts less its document-level allowance.
        self.assertEqual((rounded(standard.taxable_amount, 2), rounded(standard.total_discount, 2)), (47.99, 5.33))
        self.assertEqual(rounded(33.33 + 19.99 - standard.total_discount, 2), rounded(standard.taxable_amount, 2))
        self.assertEqual((rounded(zero.taxable_amount, 2), rounded(zero.total_discount, 2)), (45.0, 5.0))
        # BR-S-09: VAT is taxable x 15% (7.1985), within rounding; BR-Z-09: none at 0%.
        self.assertEqual(rounded(standard.tax_amount, 2), 7.2)
        self.assertLessEqual(abs(rounded(standard.taxable_amount * 0.15, 2) - rounded(standard.tax_amount, 2)), 0.01)
        self.assertEqual(zero.tax_amount, 0)
        # The allowances add up to the bill's discount, and the document's taxable total to the lines' less it.
        self.assertEqual(rounded(standard.total_discount + zero.total_discount, 2), 10.33)
        self.assertEqual(rounded(total.taxable_amount, 2), rounded(103.32 - 10.33, 2))
        # BR-DEC-01: two decimals, the way the XML writes them.
        self.assertEqual([f'{row.amount:.2f}' for row in self.tax.create_allowance_charge(self.doc(), total)],
                         ['5.33', '5.00'])

    def test_a_whole_bill_discount_on_one_rate_only(self):
        # A bill wholly at 15%: one allowance, the whole discount, its reason.
        total = self.tax_total([('S', 15.0, [self.line(100.0, 90.0, 13.5), self.line(15.0, 13.5, 2.03)])])
        self.assertEqual(self.allowances(self.doc(discount_amount=11.5), total), [('S', 11.5, 'Discount', 95)])


class TestReasonsInArabic(Base):
    """ZR-2178: a site whose language is Arabic imports ksa_compliance in Arabic."""

    lang = 'ar'

    def test_the_reasons_are_matched_by_their_own_names(self):
        self.assertEqual(self.invoice.get_zatca_discount_reason_by_name('Discount'),
                         self.invoice.InvoiceDiscountReason('Discount', 95))
        self.assertIn('Special rebate', self.invoice.get_zatca_invoice_discount_reason_list())

    def test_a_name_stored_in_arabic_by_an_older_version_still_matches(self):
        self.assertEqual(self.invoice.get_zatca_discount_reason_by_name('خصم خاص'),
                         self.invoice.InvoiceDiscountReason('Special rebate', 100))
        self.assertEqual(self.invoice.get_zatca_discount_reason_by_name('Not a reason'),
                         self.invoice.InvoiceDiscountReason(None, None))

    def test_the_allowance_keeps_its_reason_and_code_under_arabic(self):
        total = self.tax_total([('S', 15.0, [self.line(100.0, 90.0, 13.5)])])
        self.assertEqual(self.allowances(self.doc(discount_amount=10.0), total), [('S', 10.0, 'Discount', 95)])
        self.assertEqual(self.allowances(self.doc('Sales Invoice', discount_amount=10.0,
                                                  custom_zatca_discount_reason='New outlet discount'), total),
                         [('S', 10.0, 'New outlet discount', 66)])


if __name__ == '__main__':
    unittest.main()
