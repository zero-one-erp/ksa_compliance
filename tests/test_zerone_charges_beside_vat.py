"""No bench needed: the Phase 1 QR's VAT total (tag 5) is the invoice's VAT, without a delivery or service charge.

ERPNext keeps the VAT and every other addition to a bill in one table and one total (`total_taxes_and_charges`). The QR
stated that total, so a sale with 11.25 of VAT and a delivery charge of 10.00 said 21.25 beside a paper saying 11.25.
The rule is `tax_rows.py`, which zerone_print holds too, for the paper the QR is printed on. The real `invoice.py`,
`tax_rows.py` and `jinja.py` run here over a small stand-in for Frappe and ERPNext (the standard library only); the same
sale on a real site is in ksa_compliance/test_zerone_xml_totals.py.
"""

import hashlib
import importlib
import json
import logging
import sys
import unittest
from base64 import b64decode
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tax_rows_cases import ACCOUNTS, CASES, DELIVERY, VAT, row

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'ksa_compliance'
#: The rule and its table of sales. zerone_print holds the same two files (zerone_print/printing/tax_rows.py and
#: tests/tax_rows_cases.py): change them there in the same round, then write the new digest in the two tests.
SHARED = ('ksa_compliance/tax_rows.py', 'tests/tax_rows_cases.py')
DIGEST = 'b974bc5451c4b132731ee8a5f7834d845cd797cdd238b667df423471f4d2a990'


class Dict(dict):
    __getattr__ = dict.get


def flt(value, precision=None):
    value = float(value or 0)
    return value if precision is None else round(value, precision)


class Invoice(Dict):
    def precision(self, field):
        return 2


def invoice(*taxes, net=75.0, **over):
    taxes = [Dict(tax, name=f'T-{n}') for n, tax in enumerate(taxes, 1)]
    left = [tax.tax_amount_after_discount_amount for tax in taxes]
    total = round(sum(tax.tax_amount if after is None else after for tax, after in zip(taxes, left)), 2)
    return Invoice(
        {
            'doctype': 'Sales Invoice',
            'name': 'SINV-1',
            'company': 'C',
            'posting_date': '2026-12-23',
            'posting_time': '18:00:00',
            'taxes': taxes,
            'total_taxes_and_charges': total,
            'grand_total': round(net + total, 2),
            **over,
        }
    )


class ChargesCase(unittest.TestCase):
    def setUp(self):
        frappe = ModuleType('frappe')
        frappe._ = lambda text, *a, **k: text
        frappe.whitelist = lambda *a, **k: lambda fn: fn
        types = {'account_type': 0, 'root_type': 1}
        frappe.get_cached_value = lambda doctype, name, field: ACCOUNTS[name][types[field]]
        self.settings = Dict(status='Active', vat_registration_number='300000000000003')
        self.sale = None
        frappe.db = SimpleNamespace(exists=lambda doctype, name: doctype == 'Sales Invoice')
        frappe.get_value = lambda doctype, filters: 'PHASE-1'
        frappe.get_doc = lambda doctype, name: self.sale if doctype == 'Sales Invoice' else self.settings
        utils, data = ModuleType('frappe.utils'), ModuleType('frappe.utils.data')
        utils.flt = data.flt = flt
        data.getdate = data.get_time = lambda value: value
        clock = ModuleType('ksa_compliance.zatca_clock')
        clock.site_zone = lambda: None
        clock.qr_timestamp = lambda date, time, zone: f'{date}T{time}'
        modules = {
            'frappe': frappe,
            'frappe.utils': utils,
            'frappe.utils.data': data,
            'pyqrcode': ModuleType('pyqrcode'),
            'ksa_compliance.zatca_clock': clock,
            'ksa_compliance.zatca_unit': ModuleType('ksa_compliance.zatca_unit'),
        }
        doctypes = 'ksa_compliance.ksa_compliance.doctype'
        for name, attr in (
            ('semantic_version', 'Version'),
            ('erpnext.accounts.doctype.pos_invoice.pos_invoice', 'POSInvoice'),
            ('erpnext.accounts.doctype.sales_invoice.sales_invoice', 'SalesInvoice'),
            ('erpnext.setup.doctype.branch.branch', 'Branch'),
            (f'{doctypes}.zatca_business_settings.zatca_business_settings', 'ZATCABusinessSettings'),
            (
                f'{doctypes}.zatca_phase_1_business_settings.zatca_phase_1_business_settings',
                'ZATCAPhase1BusinessSettings',
            ),
        ):
            parts = name.split('.')
            for depth in range(1, len(parts)):
                modules.setdefault('.'.join(parts[:depth]), ModuleType('.'.join(parts[:depth])))
            modules[name] = ModuleType(name)
            setattr(modules[name], attr, type(attr, (), {}))
        package = modules['ksa_compliance']
        package.__path__, package.logger = [str(PACKAGE)], logging.getLogger('zatca-test')
        package.zatca_clock, package.zatca_unit = clock, modules['ksa_compliance.zatca_unit']
        patcher = mock.patch.dict(sys.modules, modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ('ksa_compliance.tax_rows', 'ksa_compliance.invoice', 'ksa_compliance.jinja'):
            sys.modules.pop(name, None)
        self.rule = importlib.import_module('ksa_compliance.invoice')
        self.jinja = importlib.import_module('ksa_compliance.jinja')

    def qr(self, sale):
        """The QR's fields by tag, read back from what the app encodes."""
        self.sale = sale
        raw = b64decode(self.jinja._generate_decoded_string(self.jinja._get_qr_inputs(sale.name)))
        fields = {}
        while raw:
            tag, size = raw[0], raw[1]
            fields[tag], raw = raw[2 : 2 + size].decode(), raw[2 + size :]
        return fields


class TestTheRule(ChargesCase):
    def test_what_is_a_charge_on_each_sale_and_what_its_qr_says(self):
        for name, taxes, beside in CASES:
            with self.subTest(name):
                sale = invoice(*taxes)
                self.assertEqual(self.rule.charges_beside_vat(sale), beside)
                self.assertEqual(float(self.qr(sale)[5]), round(sale.total_taxes_and_charges - beside, 2))

    def test_a_document_read_without_its_rows_holds_no_charge(self):
        self.assertEqual(self.rule.charges_beside_vat({'total_taxes_and_charges': 11.25}), 0)

    def test_the_rule_and_its_table_are_the_same_in_zerone_print(self):
        both = b''.join((ROOT / path).read_bytes().replace(b'\r\n', b'\n') for path in SHARED)
        self.assertEqual(hashlib.sha256(both).hexdigest(), DIGEST, 'change zerone_print too: see SHARED above')


class TestTheQr(ChargesCase):
    def test_tag_5_leaves_a_delivery_charge_out(self):
        fields = self.qr(invoice(VAT, DELIVERY))
        self.assertEqual((fields[4], fields[5]), ('96.25', '11.25'))

    def test_a_credit_note_leaves_it_out_too(self):
        back = [row('KSA VAT 15%', 'VAT 15% - C', -11.25, 15), row('رسوم توصيل', 'Delivery - C', -10.0)]
        fields = self.qr(invoice(*back, net=-75.0))
        self.assertEqual((fields[4], fields[5]), ('-96.25', '-11.25'))

    def test_the_difference_is_rounded_as_the_total_is(self):
        # 10.3 - 10.0 is 0.3000000000000007 in binary.
        fields = self.qr(invoice(row('KSA VAT 15%', 'VAT 15% - C', 0.3, 15), DELIVERY, net=2.0))
        self.assertEqual(fields[5], '0.3')

    def test_nothing_but_charges_leaves_no_vat_and_no_minus(self):
        # 3.3 - (1.1 + 2.2) is less than nothing in binary, and would print as -0.0
        fields = self.qr(invoice(row('رسوم توصيل', 'Delivery - C', 1.1), row('رسوم خدمة', 'Service - C', 2.2)))
        self.assertEqual(fields[5], '0.0')

    def test_a_sale_without_a_charge_keeps_its_qr_to_the_byte(self):
        sale = invoice(VAT)
        fields = {1: 'C', 2: '300000000000003', 3: '2026-12-23T18:00:00', 4: '86.25', 5: '11.25'}
        self.assertEqual(self.qr(sale), fields)
        self.assertIs(self.jinja._get_qr_inputs(sale.name)[4], sale.total_taxes_and_charges)

    def test_the_papers_that_carry_the_qr_print_its_vat(self):
        papers = [
            json.loads(path.read_text(encoding='utf-8'))['html'] for path in PACKAGE.glob('**/print_format/*/*.json')
        ]
        papers = [html for html in papers if 'get_zatca_phase_1_qr_for_invoice(' in html]
        self.assertEqual(len(papers), 2)
        for html in papers:
            self.assertIn('fmt_money((doc.total_taxes_and_charges - charges_beside_vat(doc)) | abs', html)
            self.assertEqual(html.count('total_taxes_and_charges'), 1)
        hooks = (PACKAGE / 'hooks.py').read_text(encoding='utf-8')
        self.assertIn("'ksa_compliance.invoice.charges_beside_vat'", hooks)


if __name__ == '__main__':
    unittest.main()
