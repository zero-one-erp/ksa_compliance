"""K2 (R-07 c): a second ZATCA unit for a company without revoking the first. No bench needed.

The rule that keeps a random pick impossible (Dot, 13 Dec 2026, «a»): the company's default unit, marked, exactly one,
never inferred from age or revoke order, signs every invoice nothing chose; a second unit signs only what is stored on
it, a credit note of one, or what a till bound to it chooses (ksa_compliance.zatca_unit). A second Active unit is
allowed, never one with another Active unit's name or serial (each is its own EGS at ZATCA). An invoice prepared
before K1 keeps the company's default unit and never asks the other apps. Runs over the stand-in of
tests/test_zerone_zatca_unit.py; ZATCA's side is the PR's sandbox list.
"""

import ast
import importlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from typing import Literal, Optional
import unittest

_spec = importlib.util.spec_from_file_location('k1_harness', Path(__file__).with_name('test_zerone_zatca_unit.py'))
k1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(k1)

PACKAGE, ZBS, ZBS_PY, SIAF_PY = k1.PACKAGE, k1.ZBS, k1.ZBS_PY, k1.SIAF_PY


class _Base(k1.Base):
    def setUp(self):
        super().setUp()
        frappe, db = self.env.frappe, self.db

        def get_all(doctype, filters=None, fields=None, pluck=None, order_by=None, **_):
            rows = db.rows(doctype, filters, order_by)
            if pluck:
                return [r.get(pluck) for r in rows]
            return [k1.Dict({f: r.get(f) for f in fields}) if fields else k1.Dict(name=r.name) for r in rows]

        def set_value(doctype, name, field, value, **_):
            db.rows(doctype, name)[0][field] = value

        def get_values(doctype, filters, fields, as_dict=False, for_update=False, **_):
            names = [fields] if isinstance(fields, str) else fields
            rows = db.rows(doctype, filters)
            if as_dict:
                return [k1.Dict({f: r.get(f) for f in names}) for r in rows]
            return [tuple(r.get(f) for f in names) for r in rows]

        frappe.get_all, db.set_value, db.get_values = get_all, set_value, get_values
        frappe.session = SimpleNamespace(user='owner@platform')
        self.comments = []
        plain_get_doc = frappe.get_doc

        def get_doc(doctype, name=None, **k):
            row = plain_get_doc(doctype, name, **k)
            row['add_comment'] = lambda kind, text: self.comments.append((row.name, text))
            return row

        frappe.get_doc = get_doc


def fthrow(msg, *a, **k):
    raise k1.ValidationError(msg)


class NewUnit:
    """A ZATCA Business Settings document as settle_default_mark sees it."""

    def __init__(self, name=None, company='Shop Co', status='Active', before=None, **values):
        self.name, self.company, self.status, self._before = name, company, status, before
        self.company_unit, self.company_unit_serial = values.pop('unit', 'RST'), values.pop('serial', 'S-new')
        self.is_default_unit, self.replaces_unit = values.pop('is_default_unit', 0), values.pop('replaces_unit', None)

    def is_new(self):
        return self._before is None

    def has_value_changed(self, field):
        return self._before.get(field) != getattr(self, field)

    def get(self, field):
        return getattr(self, field, None)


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


def constant(path, name):
    tree = ast.parse(path.read_text())
    return next(ast.literal_eval(n.value) for n in tree.body
                if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', None) == name)


class DefaultUnit(_Base):
    """The default unit (ksa_compliance.zatca_unit, ZATCABusinessSettings.for_company and for_invoice compiled from
    their source): marked, exactly one per company, never the oldest by inference."""

    def setUp(self):
        super().setUp()
        self.zu = importlib.import_module('ksa_compliance.zatca_unit')
        namespace = {'frappe': self.env.frappe, 'cast': lambda t, v: v, 'Optional': Optional, 'Literal': Literal}
        self.for_company = k1._compile(k1._class_function(ZBS_PY, 'ZATCABusinessSettings', 'for_company'), namespace)
        namespace['ZATCABusinessSettings'] = SimpleNamespace(for_company=self.for_company)
        self.for_invoice = k1._compile(k1._class_function(ZBS_PY, 'ZATCABusinessSettings', 'for_invoice'), namespace)
        self.replaced = k1._compile(k1._function(ZBS_PY, '_name_the_replaced_unit'), {})
        self.allowed = True  # the platform owner (zerone_business's hook answers is_platform_owner())
        self.env.functions['business.may_move'] = lambda: self.allowed
        self.env.hooks.setdefault('zatca_may_move_default_unit', []).append('business.may_move')

    def make(self, name, doc=None, **values):
        """A unit made as its save does: the clash check's locking read, then settle_default_mark; then inserted."""
        doc = doc or NewUnit(**values)
        others = [k1.Dict(r) for r in self.db.rows(ZBS, {'company': doc.company, 'status': 'Active'})]
        self.zu.settle_default_mark(doc, others)
        self.unit(name, company=doc.company, status=doc.status, is_default_unit=doc.is_default_unit,
                  replaces_unit=doc.replaces_unit, company_unit=doc.company_unit)
        return doc

    def test_one_unit_as_before(self):
        self.make('SHOP-1', unit='SHP')
        self.assertEqual(self.db.rows(ZBS, 'SHOP-1')[0].is_default_unit, 1)
        self.assertEqual(self.for_company('Shop Co').name, 'SHOP-1')
        self.assertIsNone(self.for_company('Other Co'))

    def test_one_unmarked_unit_before_the_patch_is_the_default(self):
        self.unit('SHOP-1')
        self.unit('SHOP-0', status='Revoked')
        self.assertEqual(self.for_company('Shop Co', strict=True).name, 'SHOP-1')

    def test_the_marked_unit_however_old(self):
        self.unit('REST-1', creation=50)
        self.unit('SHOP-1', creation=100, is_default_unit=1)
        for _ in range(3):
            self.assertEqual(self.for_company('Shop Co').name, 'SHOP-1')

    def test_two_active_units_without_a_mark_are_refused_never_guessed(self):
        self.unit('SHOP-1', creation=100)
        self.unit('REST-1', creation=200)
        with self.assertRaises(k1.ValidationError) as caught:
            self.for_company('Shop Co', strict=True)
        self.assertIn('none is its default unit', str(caught.exception))
        self.assertIsNone(self.for_company('Shop Co'))

    def test_store_unit_revoked_and_re_created_while_a_restaurant_unit_exists(self):
        # Dot's test (13 Dec): store sales still sign on the store's (new) unit. The mark follows by the one explicit
        # step re-creation includes: K's «Create New Business Settings» maps from the revoked unit and names it in
        # replaces_unit; a new unit replacing the company's revoked default unit, while no Active unit holds the mark,
        # is the default. Nothing is read from creation times.
        self.make('SHOP-1', unit='SHP')
        self.make('REST-1', unit='RST')
        self.assertEqual(self.db.rows(ZBS, 'REST-1')[0].is_default_unit, 0)
        self.invoice('SINV-1')
        self.assertEqual(self.for_invoice('SINV-1', 'Sales Invoice').name, 'SHOP-1')

        self.db.set_value(ZBS, 'SHOP-1', 'status', 'Revoked')  # K's Revoke (revoke_business_settings)
        self.invoice('SINV-2')
        with self.assertRaises(k1.ValidationError):  # the gap: refused, never given to the restaurant's unit
            self.for_invoice('SINV-2', 'Sales Invoice')
        with self.assertRaises(k1.ValidationError):  # nor can another unit be added without the mark settled
            self.make('OTHER-9', unit='OTH')

        source = self.db.rows(ZBS, 'SHOP-1')[0]
        target = NewUnit(unit='SHP')
        self.replaced(source, target)  # create_business_settings' postprocess
        self.assertEqual(target.replaces_unit, 'SHOP-1')
        self.make('SHOP-2', target)
        self.assertLess(self.db.rows(ZBS, 'REST-1')[0].creation, self.db.rows(ZBS, 'SHOP-2')[0].creation)
        self.assertEqual([r.name for r in self.db.rows(ZBS, {'company': 'Shop Co', 'is_default_unit': 1,
                                                              'status': 'Active'})], ['SHOP-2'])
        self.invoice('SINV-3')
        for invoice in ('SINV-2', 'SINV-3'):
            self.assertEqual(self.for_invoice(invoice, 'Sales Invoice').name, 'SHOP-2')

        again = NewUnit(unit='SH2', replaces_unit='SHOP-1')  # Create New from SHOP-1 a second time
        self.make('SHOP-3', again)
        self.assertEqual(again.is_default_unit, 0)
        self.assertEqual(self.for_company('Shop Co').name, 'SHOP-2')

    def test_a_system_manager_cannot_take_the_mark_in_the_gap(self):
        # ksa #22 delta review F: Create New (or an API insert naming replaces_unit) beside another Active unit moves
        # the default, so only the platform owner may; anyone else's save is refused and nothing is made
        self.make('SHOP-1', unit='SHP')
        self.make('REST-1')
        self.db.set_value(ZBS, 'SHOP-1', 'status', 'Revoked')
        self.allowed = False
        with self.assertRaises(k1.ValidationError) as caught:
            self.make('SHOP-2', NewUnit(unit='SHP', replaces_unit='SHOP-1'))
        self.assertIn('Only the platform owner', str(caught.exception))
        self.assertEqual(self.db.rows(ZBS, 'SHOP-2'), [])
        with self.assertRaises(k1.ValidationError):
            self.zu.set_default_unit('REST-1')
        self.assertEqual([r.name for r in self.db.rows(ZBS, {'is_default_unit': 1})], ['SHOP-1'])
        self.allowed = True
        self.make('SHOP-2', NewUnit(unit='SHP', replaces_unit='SHOP-1'))
        self.assertEqual(self.for_company('Shop Co').name, 'SHOP-2')

    def test_both_revoked_the_restaurant_re_created_first_never_takes_the_default(self):
        # Review B of #23: a System Manager revokes the store's default and the restaurant's unit, then re-creates the
        # restaurant's first. With no Active unit left, creation order must not hand it the mark: once a company has had
        # a default, only its revoked default's replacement takes it (or the platform owner's action).
        self.make('SHOP-1', unit='SHP')
        self.make('REST-1', unit='RST')
        self.db.set_value(ZBS, 'SHOP-1', 'status', 'Revoked')
        self.db.set_value(ZBS, 'REST-1', 'status', 'Revoked')
        for allowed in (False, True):  # not by a System Manager, nor implicitly for the platform owner
            self.allowed = allowed
            with self.assertRaises(k1.ValidationError) as caught:
                self.make('REST-2', NewUnit(unit='RST', replaces_unit='REST-1'))
            self.assertIn('replacement of its revoked default unit first', str(caught.exception))
            self.assertEqual(self.db.rows(ZBS, 'REST-2'), [])
        self.allowed = False  # the store's own renewal, with nothing else Active, needs no one's leave
        self.make('SHOP-2', NewUnit(unit='SHP', replaces_unit='SHOP-1'))
        self.make('REST-2', NewUnit(unit='RST', replaces_unit='REST-1'))
        self.assertEqual([r.name for r in self.db.rows(ZBS, {'is_default_unit': 1, 'status': 'Active'})], ['SHOP-2'])
        self.invoice('SINV-9')
        self.assertEqual(self.for_invoice('SINV-9', 'Sales Invoice').name, 'SHOP-2')

    def test_the_replacement_of_the_default_keeps_its_unit_name(self):
        # Review F1 of #23 (and #22's): only the store's own lineage takes the mark, so a replacement under another
        # unit's name (the restaurant's) is refused, by anyone; the serial is its own (no_copy, a new EGS)
        self.make('SHOP-1', unit='SHP')
        self.db.set_value(ZBS, 'SHOP-1', 'status', 'Revoked')
        for name in ('RST', '', None):
            with self.assertRaises(k1.ValidationError) as caught:
                self.make('SHOP-2', NewUnit(unit=name, replaces_unit='SHOP-1'))
            self.assertIn('keeps its unit name SHP', str(caught.exception))
        self.assertEqual(self.db.rows(ZBS, 'SHOP-2'), [])
        self.make('SHOP-2', NewUnit(unit=' SHP ', replaces_unit='SHOP-1'))
        self.assertEqual(self.for_company('Shop Co').name, 'SHOP-2')

    def test_with_no_app_to_say_who_may_nobody_moves_it(self):
        self.env.hooks['zatca_may_move_default_unit'] = []
        self.make('SHOP-1', unit='SHP')
        self.make('REST-1')
        with self.assertRaises(k1.ValidationError):
            self.zu.set_default_unit('REST-1')

    def test_one_unit_renewed_needs_no_one_s_leave(self):
        # A company with one unit (most): its Revoke → Create New is K's own renewal, as before; nothing is moved
        self.allowed = False
        self.make('SHOP-1', unit='SHP')
        self.db.set_value(ZBS, 'SHOP-1', 'status', 'Revoked')
        self.make('SHOP-2', NewUnit(unit='SHP', replaces_unit='SHOP-1'))
        self.assertEqual(self.for_company('Shop Co').name, 'SHOP-2')

    def test_create_new_from_a_revoked_unit_that_was_not_the_default_takes_no_mark(self):
        self.make('SHOP-1', unit='SHP')
        self.make('REST-1')
        self.db.set_value(ZBS, 'REST-1', 'status', 'Revoked')
        doc = self.make('REST-2', NewUnit(unit='RS2', replaces_unit='REST-1'))
        self.assertEqual(doc.is_default_unit, 0)
        self.assertEqual(self.for_company('Shop Co').name, 'SHOP-1')

    def test_the_mark_is_never_changed_by_a_save(self):
        self.make('SHOP-1', unit='SHP')
        self.make('REST-1')
        for doc in (NewUnit('REST-1', before={'is_default_unit': 0}, is_default_unit=1),
                    NewUnit('SHOP-1', before={'is_default_unit': 1}, is_default_unit=0)):
            others = [k1.Dict(r) for r in self.db.rows(ZBS, {'company': 'Shop Co', 'status': 'Active',
                                                             'name': ['!=', doc.name]})]
            with self.assertRaises(k1.ValidationError):
                self.zu.settle_default_mark(doc, others)
        sent = NewUnit(is_default_unit=1)  # a client's value on a new unit is not taken
        self.make('OTHER-1', sent)
        self.assertEqual(sent.is_default_unit, 0)

    def test_a_revoked_default_made_active_again_beside_the_new_default_is_refused(self):
        self.make('SHOP-1', unit='SHP')
        self.db.set_value(ZBS, 'SHOP-1', 'status', 'Revoked')
        self.make('SHOP-2', NewUnit(unit='SHP', replaces_unit='SHOP-1'))
        doc = NewUnit('SHOP-1', before={'is_default_unit': 1}, is_default_unit=1)
        with self.assertRaises(k1.ValidationError) as caught:
            self.zu.settle_default_mark(doc, [k1.Dict(self.db.rows(ZBS, 'SHOP-2')[0])])
        self.assertIn('more than one default', str(caught.exception))

    def test_the_platform_owner_moves_it_and_it_is_recorded(self):
        self.make('SHOP-1', unit='SHP')
        self.make('REST-1')
        self.assertEqual(self.zu.set_default_unit('REST-1'),
                         {'company': 'Shop Co', 'default_unit': 'REST-1', 'previous': ['SHOP-1']})
        self.assertEqual(self.for_company('Shop Co').name, 'REST-1')
        self.assertEqual(self.db.rows(ZBS, 'SHOP-1')[0].is_default_unit, 0)
        note = 'Default ZATCA unit of Shop Co moved from SHOP-1 to REST-1 by owner@platform'
        self.assertEqual(self.comments, [('SHOP-1', note), ('REST-1', note)])
        self.db.set_value(ZBS, 'SHOP-1', 'status', 'Revoked')
        with self.assertRaises(k1.ValidationError):
            self.zu.set_default_unit('SHOP-1')

    def test_the_patch_marks_each_company_s_one_active_unit_and_guesses_none(self):
        self.unit('SHOP-0', status='Revoked')
        self.unit('SHOP-1')
        self.unit('OTHER-1', company='Other Co')
        self.unit('OTHER-2', company='Other Co')
        self.db.add('Company', 'Third Co')
        self.unit('THIRD-1', company='Third Co', is_default_unit=1)
        self.unit('THIRD-2', company='Third Co')
        patch = importlib.import_module('ksa_compliance.patches._2026_12_13_mark_default_unit')
        for _ in range(2):
            patch.execute()
            self.assertEqual(sorted(r.name for r in self.db.rows(ZBS, {'is_default_unit': 1})), ['SHOP-1', 'THIRD-1'])

    def test_create_new_hands_the_postprocess_to_the_mapper(self):
        mapper = ast.unparse(k1._function(ZBS_PY, 'create_business_settings'))
        self.assertIn('target_doc, _name_the_replaced_unit)', mapper)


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
                     'UNIT_CLASH': constant(ZBS_PY, 'UNIT_CLASH')}
        refuse = k1._compile(k1._class_function(ZBS_PY, 'ZATCABusinessSettings', 'refuse_a_clashing_unit'), namespace)
        self.Unit = type('Unit', (NewUnit,), {'refuse_a_clashing_unit': refuse})
        self.unit('SHOP-1', company_unit='SHP', company_unit_serial='1-ZeroOne|2-ERPNext|3-aaaa', is_default_unit=1)
        self.unit('SHOP-0', status='Revoked', company_unit='RST', company_unit_serial='1-ZeroOne|2-ERPNext|3-old0')
        self.unit('OTHER-1', company='Other Co', company_unit='RST', company_unit_serial='1-ZeroOne|2-ERPNext|3-bbbb')

    def new(self, unit='RST', serial='1-ZeroOne|2-ERPNext|3-cccc', **values):
        name = values.get('name')
        before = self.db.rows(ZBS, name)[0] if name else None
        doc = self.Unit(name, values.get('company', 'Shop Co'), values.get('status', 'Active'),
                        before=before and k1.Dict(before), unit=unit, serial=serial,
                        is_default_unit=before.get('is_default_unit') if before else 0)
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

    def test_each_hook_is_defined_once_and_validate_keeps_the_openings_refusal(self):
        # The 0.5.5 set merges #19 (openings) and #22 (this rule): each added its own `validate`, and a second def
        # silently replaces the first, so the clash check above would not run on a save.
        tree = ast.parse(ZBS_PY.read_text())
        klass = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == 'ZATCABusinessSettings')
        defined = [n.name for n in klass.body if isinstance(n, ast.FunctionDef)]
        for name in ('validate', 'before_insert'):
            self.assertEqual(defined.count(name), 1, name)
        body = [ast.unparse(line) for line in k1._class_function(ZBS_PY, 'ZATCABusinessSettings', 'validate').body]
        self.assertEqual(body, ['self.refuse_a_clashing_unit()', 'self.refuse_drafts_on_switch_on()'])


class PauseAndDefaultUnitInSending(_Base):
    """zatca_sending as it is: the company's pause covers every unit; the manager check reads the default unit."""

    def setUp(self):
        super().setUp()
        self.sending = importlib.import_module('ksa_compliance.zatca_sending')
        self.invoice('SINV-1', posting_date=None, posting_time=None)

    def test_a_row_without_a_unit_is_paused_when_any_active_unit_is(self):
        self.unit('SHOP-1', paused=0, is_default_unit=1)
        self.unit('REST-1', paused=0)
        self.unit('SHOP-0', status='Revoked', paused=1)
        row = k1.Dict(invoice_doctype='Sales Invoice', sales_invoice='SINV-1', business_settings=None)
        self.assertFalse(self.sending.ModeResolver().paused(row))
        self.db.set_value(ZBS, 'REST-1', 'sending_paused', 1)  # set_sending_paused sets every unit at once
        self.assertTrue(self.sending.ModeResolver().paused(row))
        self.assertFalse(self.sending.ModeResolver().paused(k1.Dict(row, business_settings='SHOP-1')))

    def test_pausing_the_company_pauses_every_active_unit(self):
        self.unit('SHOP-1', creation=100)
        self.unit('REST-1', creation=200)
        self.unit('SHOP-0', status='Revoked', creation=50)
        frappe, db, written = self.env.frappe, self.db, []
        frappe.has_permission = lambda *a, **k: True
        db.set_value = lambda doctype, name, field, value, **k: written.append((name, field, value))
        frappe.get_doc = lambda doctype, name: SimpleNamespace(add_comment=lambda *a, **k: None)
        self.sending._check_sending_manager = lambda company, *a: 'SHOP-1'
        self.assertEqual(self.sending.set_sending_paused('Shop Co', 1), {'company': 'Shop Co', 'sending_paused': 1})
        self.assertEqual(written, [('REST-1', 'sending_paused', 1), ('SHOP-1', 'sending_paused', 1)])

    def test_pausing_needs_write_on_every_unit(self):
        self.unit('SHOP-1', creation=100)
        self.unit('REST-1', creation=200)
        frappe, db, written = self.env.frappe, self.db, []
        frappe.has_permission = lambda doctype, ptype, doc=None, **k: doc == 'SHOP-1'
        frappe.PermissionError = PermissionError
        db.set_value = lambda *a, **k: written.append(a)
        self.sending._check_sending_manager = lambda company, *a: 'SHOP-1'
        with self.assertRaises(PermissionError):
            self.sending.set_sending_paused('Shop Co', 1)
        self.assertEqual(written, [])

    def test_the_manager_check_and_the_print_take_the_default_unit(self):
        check = ast.unparse(k1._function(PACKAGE / 'zatca_sending.py', '_check_sending_manager'))
        self.assertIn('settings = default_unit(company, strict=False)', check)
        printed = ast.unparse(k1._function(PACKAGE / 'jinja.py', '_company_unit_with_integration'))
        self.assertIn('ZATCABusinessSettings.for_company(company, include_revoked=True)', printed)

    def test_no_unit_is_chosen_by_age_anywhere(self):
        for path in (ZBS_PY, PACKAGE / 'zatca_sending.py', PACKAGE / 'jinja.py', PACKAGE / 'zatca_unit.py'):
            text = path.read_text()
            self.assertNotIn('FIRST_UNIT_ORDER', text, path.name)
            self.assertNotIn('creation asc', text, path.name)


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
