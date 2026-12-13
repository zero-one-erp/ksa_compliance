"""K2 (R-07 c): a second ZATCA unit for a company without revoking the first. No bench needed.

The rule that keeps a random pick impossible: the company's first unit (its oldest Active one) signs every invoice
nothing chose, every time; a second unit signs only what is stored on it, a credit note of one, or what a till bound
to it chooses (ksa_compliance.zatca_unit). A second Active unit is allowed, never one with another Active unit's name
or serial (each is its own EGS at ZATCA). An invoice prepared before K1 keeps the company's first unit and never asks
the other apps. Runs over the stand-in of tests/test_zerone_zatca_unit.py; ZATCA's side is the PR's sandbox list.
"""

import ast
import importlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
import unittest

_spec = importlib.util.spec_from_file_location('k1_harness', Path(__file__).with_name('test_zerone_zatca_unit.py'))
k1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(k1)

PACKAGE, ZBS, ZBS_PY, SIAF_PY = k1.PACKAGE, k1.ZBS, k1.ZBS_PY, k1.SIAF_PY


class _Base(k1.Base):
    pass


class PreparedBeforeK1(_Base):
    """K1's review, F1: an invoice prepared with no unit stored is the company's, never a hook's."""

    def setUp(self):
        super().setUp()
        self.zu = importlib.import_module('ksa_compliance.zatca_unit')
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.asked = []
        self.hook('business.till_unit', lambda invoice: self.asked.append(invoice.name) or 'REST-1')

    def test_a_prepared_invoice_without_a_stored_unit(self):
        self.invoice('SINV-OLD')
        self.siaf('SINV-OLD-AF-1', 'SINV-OLD', None)
        self.assertIsNone(self.zu.chosen_unit('Sales Invoice', 'SINV-OLD', 'Shop Co'))
        self.assertEqual(self.asked, [])

    def test_a_credit_note_of_one(self):
        self.invoice('SINV-OLD')
        self.siaf('SINV-OLD-AF-1', 'SINV-OLD', None)
        self.invoice('SINV-RET', is_return=1, return_against='SINV-OLD')
        self.assertIsNone(self.zu.chosen_unit('Sales Invoice', 'SINV-RET', 'Shop Co'))
        self.assertEqual(self.asked, [])

    def test_a_new_invoice_still_asks(self):
        self.invoice('SINV-NEW')
        self.assertEqual(self.zu.chosen_unit('Sales Invoice', 'SINV-NEW', 'Shop Co'), 'REST-1')


class FirstUnit(_Base):
    """ZATCABusinessSettings.for_company, compiled from its source: the oldest Active unit, whatever the row order."""

    def setUp(self):
        super().setUp()
        namespace = {'frappe': self.env.frappe, 'cast': lambda t, v: v, 'Optional': Optional,
                     'ZATCABusinessSettings': None, 'FIRST_UNIT_ORDER': self.constant(ZBS_PY, 'FIRST_UNIT_ORDER')}
        node = k1._class_function(ZBS_PY, 'ZATCABusinessSettings', 'for_company')
        self.for_company = k1._compile(node, namespace)

    @staticmethod
    def constant(path, name):
        tree = ast.parse(path.read_text())
        return next(ast.literal_eval(n.value) for n in tree.body
                    if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', None) == name)

    def test_the_oldest_active_unit_even_when_it_is_not_the_first_row(self):
        self.unit('REST-1', creation=200)  # read first by an unordered query
        self.unit('SHOP-1', creation=100)
        self.unit('SHOP-0', status='Revoked', creation=50)
        for _ in range(3):
            self.assertEqual(self.for_company('Shop Co').name, 'SHOP-1')

    def test_one_unit_as_before(self):
        self.unit('SHOP-1')
        self.assertEqual(self.for_company('Shop Co').name, 'SHOP-1')
        self.assertIsNone(self.for_company('Other Co'))


class ClashingUnit(_Base):
    """refuse_a_clashing_unit, compiled from its source: a second Active unit, never with the same name or serial."""

    def setUp(self):
        super().setUp()
        self.calls = []
        db = self.env.frappe.db
        plain = db.get_value

        def get_value(doctype, filters, fieldname='name', **kw):
            self.calls.append(('get_value', doctype, kw.get('for_update')))
            return plain(doctype, filters, fieldname, **kw)

        def get_values(doctype, filters, fields, as_dict=False, for_update=False, **kw):
            self.calls.append(('get_values', doctype, for_update))
            return [k1.Dict({f: r.get(f) for f in fields}) for r in db.rows(doctype, filters)]

        frappe = SimpleNamespace(db=SimpleNamespace(get_value=get_value, get_values=get_values))

        def fthrow(msg, *a, **k):
            raise k1.ValidationError(msg)

        namespace = {'frappe': frappe, '_': lambda t: t, 'fthrow': fthrow,
                     'UNIT_CLASH': FirstUnit.constant(ZBS_PY, 'UNIT_CLASH')}
        refuse = k1._compile(k1._class_function(ZBS_PY, 'ZATCABusinessSettings', 'refuse_a_clashing_unit'), namespace)
        self.Unit = type('Unit', (), {'refuse_a_clashing_unit': refuse})
        self.unit('SHOP-1', company_unit='SHP', company_unit_serial='1-ZeroOne|2-ERPNext|3-aaaa')
        self.unit('SHOP-0', status='Revoked', company_unit='RST', company_unit_serial='1-ZeroOne|2-ERPNext|3-old0')
        self.unit('OTHER-1', company='Other Co', company_unit='RST', company_unit_serial='1-ZeroOne|2-ERPNext|3-bbbb')

    def new(self, unit='RST', serial='1-ZeroOne|2-ERPNext|3-cccc', **values):
        doc = self.Unit()
        doc.name, doc.company, doc.status, doc.company_unit, doc.company_unit_serial = (
            values.get('name'), values.get('company', 'Shop Co'), values.get('status', 'Active'), unit, serial)
        return doc

    def test_a_second_unit_with_its_own_name_and_serial(self):
        self.new().refuse_a_clashing_unit()  # beside SHOP-1; a revoked one and another company's may share its name

    def test_the_same_name_or_serial_is_refused(self):
        for doc in (self.new(unit='SHP'), self.new(unit=' SHP '), self.new(serial='1-ZeroOne|2-ERPNext|3-aaaa')):
            with self.assertRaises(k1.ValidationError) as caught:
                doc.refuse_a_clashing_unit()
            self.assertIn('SHOP-1', str(caught.exception))

    def test_a_unit_saved_again_is_not_its_own_clash(self):
        self.new(unit='SHP', serial='1-ZeroOne|2-ERPNext|3-aaaa', name='SHOP-1').refuse_a_clashing_unit()

    def test_a_revoked_unit_made_active_again_is_checked(self):
        doc = self.new(unit='SHP', name='SHOP-0')
        with self.assertRaises(k1.ValidationError):
            doc.refuse_a_clashing_unit()
        self.new(unit='SHP', name='SHOP-0', status='Revoked').refuse_a_clashing_unit()

    def test_the_company_row_is_locked_before_the_locking_read(self):
        self.new().refuse_a_clashing_unit()
        self.assertEqual(self.calls, [('get_value', 'Company', True), ('get_values', ZBS, True)])

    def test_it_runs_on_validate_and_before_any_tax_account(self):
        for name in ('validate', 'before_insert'):
            body = k1._class_function(ZBS_PY, 'ZATCABusinessSettings', name).body
            self.assertEqual(ast.unparse(body[0]), 'self.refuse_a_clashing_unit()', name)


class PauseAndFirstUnitInSending(_Base):
    """zatca_sending as it is: the company's pause covers every unit; a row with no unit reads the first unit."""

    def setUp(self):
        super().setUp()
        self.sending = importlib.import_module('ksa_compliance.zatca_sending')
        self.invoice('SINV-1', posting_date=None, posting_time=None)

    def test_a_row_without_a_unit_reads_the_first_unit_s_pause(self):
        self.unit('REST-1', creation=200, paused=1)  # read first by an unordered query
        self.unit('SHOP-1', creation=100, paused=0)
        row = k1.Dict(invoice_doctype='Sales Invoice', sales_invoice='SINV-1', business_settings=None)
        self.assertFalse(self.sending.ModeResolver().paused(row))
        self.assertTrue(self.sending.ModeResolver().paused(k1.Dict(row, business_settings='REST-1')))

    def test_pausing_the_company_pauses_every_active_unit(self):
        self.unit('SHOP-1', creation=100)
        self.unit('REST-1', creation=200)
        self.unit('SHOP-0', status='Revoked', creation=50)
        frappe, db, written = self.env.frappe, self.db, []
        frappe.get_all = lambda doctype, filters=None, pluck=None, order_by=None, **k: [
            r[pluck] for r in db.rows(doctype, filters, order_by)]
        frappe.has_permission = lambda *a, **k: True
        db.set_value = lambda doctype, name, field, value, **k: written.append((name, field, value))
        frappe.get_doc = lambda doctype, name: SimpleNamespace(add_comment=lambda *a, **k: None)
        self.sending._check_sending_manager = lambda company, *a: 'SHOP-1'
        self.assertEqual(self.sending.set_sending_paused('Shop Co', 1), {'company': 'Shop Co', 'sending_paused': 1})
        self.assertEqual(written, [('SHOP-1', 'sending_paused', 1), ('REST-1', 'sending_paused', 1)])

    def test_pausing_needs_write_on_every_unit(self):
        self.unit('SHOP-1', creation=100)
        self.unit('REST-1', creation=200)
        frappe, db, written = self.env.frappe, self.db, []
        frappe.get_all = lambda doctype, filters=None, pluck=None, order_by=None, **k: [
            r[pluck] for r in db.rows(doctype, filters, order_by)]
        frappe.has_permission = lambda doctype, ptype, doc=None, **k: doc == 'SHOP-1'
        frappe.PermissionError = PermissionError
        db.set_value = lambda *a, **k: written.append(a)
        self.sending._check_sending_manager = lambda company, *a: 'SHOP-1'
        with self.assertRaises(PermissionError):
            self.sending.set_sending_paused('Shop Co', 1)
        self.assertEqual(written, [])

    def test_the_manager_check_and_the_print_take_the_first_unit(self):
        check = ast.unparse(k1._function(PACKAGE / 'zatca_sending.py', '_check_sending_manager'))
        self.assertIn('order_by=FIRST_UNIT_ORDER', check)
        printed = ast.unparse(k1._function(PACKAGE / 'jinja.py', 'get_phase_2_print_format_details'))
        self.assertIn("order_by='status asc, creation asc, name asc'", printed)


class PresetUnit(_Base):
    """K1's review, F2: a unit preset on the additional fields (not chosen by the caller) must be Active."""

    def test_a_revoked_preset_unit_is_refused(self):
        def fthrow(msg, *a, **k):
            raise k1.ValidationError(msg)

        namespace = {'frappe': self.env.frappe, 'cast': lambda t, v: v, 'ZATCABusinessSettings': None,
                     'fthrow': fthrow, 'Optional': Optional, '_': lambda text: text}
        signing = k1._compile(k1._class_function(SIAF_PY, 'SalesInvoiceAdditionalFields', '_signing_unit'), namespace)
        use_unit = k1._compile(k1._class_function(SIAF_PY, 'SalesInvoiceAdditionalFields', 'use_unit'), namespace)
        Doc = type('Doc', (), {'_signing_unit': signing, 'use_unit': use_unit})
        self.unit('SHOP-0', status='Revoked')
        self.unit('SHOP-1')
        for unit, refused in (('SHOP-0', True), ('SHOP-1', False)):
            doc = Doc()
            doc.flags, doc.sales_invoice, doc.invoice_doctype, doc.business_settings = (
                k1.Dict(), 'SINV-1', 'Sales Invoice', unit)
            if refused:
                with self.assertRaises(k1.ValidationError):
                    doc._signing_unit('Shop Co')
            else:
                self.assertEqual(doc._signing_unit('Shop Co').name, unit)


if __name__ == '__main__':
    unittest.main()
