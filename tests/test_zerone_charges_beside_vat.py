"""No bench needed: the Phase 1 QR's VAT total (tag 5) is the invoice's VAT alone, never a delivery or service charge.

ERPNext keeps the VAT and every other addition to a bill in one table and one total (`total_taxes_and_charges`). The QR
stated that total, so a sale with 11.25 of VAT and a delivery charge of 10.00 said 21.25 beside a paper saying 11.25.
The real `invoice.py` and `jinja.py` run here over a small stand-in for Frappe and ERPNext (the standard library only);
the same sale on a real site is in ksa_compliance/test_zerone_xml_totals.py.
"""
import importlib
import logging
import sys
import unittest
from base64 import b64decode
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'
#: The accounts of the sales below: (account type, root type), as ERPNext's chart keeps them.
ACCOUNTS = {
    'VAT 15% - C': ('Tax', 'Liability'),
    'ضريبة المخرجات - C': ('Tax', 'Liability'),
    'Tobacco fee due - C': ('Tax', 'Liability'),
    'Output 15% - C': ('', 'Liability'),
    'Courier dues - C': ('', 'Liability'),
    'Delivery - C': ('Income Account', 'Income'),
    'Freight - C': ('Chargeable', 'Expense'),
    'VAT booked as an expense - C': ('', 'Expense'),
}


class Dict(dict):
    __getattr__ = dict.get


def flt(value, precision=None):
    value = float(value or 0)
    return value if precision is None else round(value, precision)


def row(description, account, amount, rate=0, **over):
    charge_type = 'On Net Total' if rate else 'Actual'
    return Dict({'description': description, 'account_head': account, 'rate': rate, 'charge_type': charge_type,
                 'tax_amount': amount, 'tax_amount_after_discount_amount': amount, **over})


VAT = row('KSA VAT 15%', 'VAT 15% - C', 11.25, 15)
DELIVERY = row('رسوم توصيل', 'Delivery - C', 10.0)


class Invoice(Dict):
    def precision(self, field):
        return 2


def invoice(*taxes, net=75.0, **over):
    total = round(sum(tax.tax_amount_after_discount_amount for tax in taxes), 2)
    return Invoice({'doctype': 'Sales Invoice', 'name': 'SINV-1', 'company': 'C', 'posting_date': '2026-12-23',
                    'posting_time': '18:00:00', 'taxes': list(taxes), 'total_taxes_and_charges': total,
                    'grand_total': round(net + total, 2), **over})


class ChargesCase(unittest.TestCase):
    def setUp(self):
        frappe = ModuleType('frappe')
        frappe._ = lambda text, *a, **k: text
        frappe.whitelist = lambda *a, **k: (lambda fn: fn)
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
        modules = {'frappe': frappe, 'frappe.utils': utils, 'frappe.utils.data': data,
                   'pyqrcode': ModuleType('pyqrcode'), 'ksa_compliance.zatca_clock': clock,
                   'ksa_compliance.zatca_unit': ModuleType('ksa_compliance.zatca_unit')}
        doctypes = 'ksa_compliance.ksa_compliance.doctype'
        for name, attr in (
            ('semantic_version', 'Version'),
            ('erpnext.accounts.doctype.pos_invoice.pos_invoice', 'POSInvoice'),
            ('erpnext.accounts.doctype.sales_invoice.sales_invoice', 'SalesInvoice'),
            ('erpnext.setup.doctype.branch.branch', 'Branch'),
            (f'{doctypes}.zatca_business_settings.zatca_business_settings', 'ZATCABusinessSettings'),
            (f'{doctypes}.zatca_phase_1_business_settings.zatca_phase_1_business_settings',
             'ZATCAPhase1BusinessSettings'),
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
        for name in ('ksa_compliance.invoice', 'ksa_compliance.jinja'):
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
            fields[tag], raw = raw[2:2 + size].decode(), raw[2 + size:]
        return fields


class TestTheRule(ChargesCase):
    def test_what_is_a_charge_and_what_is_vat(self):
        beside = [
            ('a delivery charge', [VAT, DELIVERY], 10),
            ('a delivery charge that is itself taxed', [DELIVERY, row('KSA VAT 15%', 'VAT 15% - C', 12.75, 15,
                                                                     charge_type='On Previous Row Total')], 10),
            ('VAT that only says «ضريبة»', [row('ضريبة 15%', 'ضريبة المخرجات - C', 11.25, 15), DELIVERY], 10),
            ('VAT known by its rate alone', [row('Output', 'Output 15% - C', 11.25, 15), DELIVERY], 10),
            ('a delivery charge and no VAT row', [DELIVERY], 10),
            ('freight on an expense account', [VAT, row('Freight', 'Freight - C', 10.0)], 10),
            ('a charge that says it includes VAT',
             [VAT, row('رسوم توصيل شاملة ضريبة القيمة المضافة', 'Delivery - C', 10.0)], 10),
            ('a charge with the letters «vat»', [VAT, row('Private courier', 'Courier dues - C', 10.0)], 10),
            ('a service charge by rate', [row('رسوم خدمة 10%', 'Delivery - C', 7.5, 10), VAT], 7.5),
            ('a fee on a tax account of its own', [VAT, row('رسوم التبغ', 'Tobacco fee due - C', 10.0)], 10),
            ('two charges', [VAT, DELIVERY, row('Freight', 'Freight - C', 2.5)], 12.5),
        ]
        for name, taxes, expected in beside:
            with self.subTest(name):
                self.assertEqual(self.rule.charges_beside_vat(invoice(*taxes)), expected)

    def test_an_invoice_whose_rows_are_all_vat_holds_no_charge(self):
        alone = [
            ('the standard row', [VAT]),
            ('no row at all', []),
            ('an exempt sale', [row('KSA VAT 0%', 'VAT 15% - C', 0.0)]),
            ('VAT on the goods and on the delivery, on one account',
             [VAT, row('ضريبة التوصيل', 'VAT 15% - C', 1.5, 15)]),
            ('ه for ة', [row('ضريبة القيمه المضافه', 'Output 15% - C', 11.25, 15)]),
            # Nothing says these three are VAT as it should; nothing else on the invoice is, so they stay as they were.
            ('VAT set up on an expense account', [row('VAT 15%', 'VAT booked as an expense - C', 11.25, 15)]),
            ('an amount with no name for it', [row('Output', 'Output 15% - C', 11.25)]),
            ('a service charge by rate, alone', [row('رسوم خدمة 10%', 'Delivery - C', 7.5, 10)]),
        ]
        for name, taxes in alone:
            with self.subTest(name):
                self.assertEqual(self.rule.charges_beside_vat(invoice(*taxes)), 0)

    def test_a_charge_counts_after_the_discount_even_when_that_leaves_nothing(self):
        free = row('رسوم توصيل', 'Delivery - C', 10.0, tax_amount_after_discount_amount=0.0)
        self.assertEqual(self.rule.charges_beside_vat(invoice(VAT, free)), 0)
        old = row('رسوم توصيل', 'Delivery - C', 10.0, tax_amount_after_discount_amount=None)
        self.assertEqual(self.rule.charges_beside_vat(Dict(taxes=[VAT, old])), 10)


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

    def test_a_sale_without_a_charge_keeps_its_qr_to_the_byte(self):
        sale = invoice(VAT)
        fields = {1: 'C', 2: '300000000000003', 3: '2026-12-23T18:00:00', 4: '86.25', 5: '11.25'}
        self.assertEqual(self.qr(sale), fields)
        self.assertIs(self.jinja._get_qr_inputs(sale.name)[4], sale.total_taxes_and_charges)


if __name__ == '__main__':
    unittest.main()
