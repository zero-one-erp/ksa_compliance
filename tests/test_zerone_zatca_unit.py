"""K1 (R-07 c): which ZATCA unit signs an invoice, stored on it and read by every later step. No bench needed.

The real ``zatca_unit.py`` and ``zatca_sending.py`` run over a small stand-in for Frappe (an in-memory table per
DocType); ``ZATCABusinessSettings.for_invoice`` and the additional fields' ``use_unit``/``_signing_unit`` are compiled
from their source into the same stand-in. The callers (send, resend, print, compliance checks, the submit hooks) are
read from the source. With one Active unit per company every answer is that unit, as before; the class
``OneUnitAsBefore`` also passes on zerone/main where it does not need the new module. Whether ZATCA accepts two units
of one company, each with its own counter and previous hash, and a credit note across units, is proven only in ZATCA's
sandbox (the PR's sandbox list). The site test is ksa_compliance/test_zerone_zatca_unit.py.
"""

import ast
import importlib
import logging
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from typing import Literal, Optional
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'ksa_compliance'
DOCTYPES = PACKAGE / 'ksa_compliance' / 'doctype'
SIAF_PY = DOCTYPES / 'sales_invoice_additional_fields' / 'sales_invoice_additional_fields.py'
ZBS_PY = DOCTYPES / 'zatca_business_settings' / 'zatca_business_settings.py'
ZBS = 'ZATCA Business Settings'
SIAF = 'Sales Invoice Additional Fields'


class Dict(dict):
    __getattr__ = dict.get

    def __setattr__(self, key, value):
        self[key] = value


class ValidationError(Exception):
    pass


class FakeDB:
    """Rows by DocType and name; filters as Frappe takes them (a name, or a dict of values, 'is set', '!=', 'in')."""

    def __init__(self):
        self.tables = {}
        self.clock = 0

    def add(self, table, name, **values):
        self.clock += 1
        row = Dict(name=name, creation=values.pop('creation', self.clock), **values)
        self.tables.setdefault(table, {})[name] = row
        return row

    @staticmethod
    def _match(row, filters):
        for key, want in filters.items():
            have = row.get(key)
            if isinstance(want, (list, tuple)):
                op, arg = want
                checks = {'is': lambda: bool(have) == (arg == 'set'), '!=': lambda: have != arg,
                          'in': lambda: have in arg}
                ok = checks[op]()
                if not ok:
                    return False
            elif have != want:
                return False
        return True

    def rows(self, doctype, filters=None, order_by=None):
        rows = list(self.tables.get(doctype, {}).values())
        rows = [r for r in rows if (r.name == filters if isinstance(filters, str) else self._match(r, filters or {}))]
        for part in reversed([p.split() for p in (order_by or '').split(',') if p.strip()]):
            field, direction = part[0], (part[1] if len(part) > 1 else 'asc')
            rows.sort(key=lambda r: r.get(field), reverse=direction == 'desc')
        return rows

    def get_value(self, doctype, filters, fieldname='name', as_dict=False, order_by=None, **_):
        rows = self.rows(doctype, filters, order_by)
        if not rows:
            return None
        row = rows[0]
        if isinstance(fieldname, (list, tuple)):
            if as_dict:
                return Dict({f: row.get(f) for f in fieldname})
            return row.get(fieldname[0]) if len(fieldname) == 1 else tuple(row.get(f) for f in fieldname)
        return row.get(fieldname)

    def exists(self, doctype, filters):
        rows = self.rows(doctype, filters)
        return rows[0].name if rows else None


def stand_in():
    """A Frappe stand-in, the ksa_compliance package pointing at the real sources, and a patcher to undo it."""
    db = FakeDB()
    hooks, functions = {}, {}
    frappe = ModuleType('frappe')
    frappe._dict = Dict
    frappe._ = lambda text, *a, **k: text
    frappe.db = db
    frappe.flags = SimpleNamespace(in_test=True)
    frappe.ValidationError = ValidationError

    def throw(msg, exc=ValidationError, *a, **k):
        raise exc(msg)

    frappe.throw = throw
    frappe.get_hooks = lambda name: list(hooks.get(name, []))
    frappe.get_attr = lambda path: functions[path]
    frappe.get_doc = lambda doctype, name=None, **k: db.rows(doctype, name)[0] if db.rows(doctype, name) else throw(
        f'{doctype} {name} not found')
    frappe.whitelist = lambda *a, **k: (lambda fn: fn)
    utils = ModuleType('frappe.utils')
    utils.cint = lambda v: int(float(v or 0))
    utils.now_datetime = utils.get_datetime = utils.get_time = utils.getdate = lambda v=None: v
    # ksa_compliance.openings (#19) is imported by zatca_sending: the names it takes from frappe.utils.
    utils.flt = lambda v, *a, **k: float(v or 0)
    utils.escape_html = lambda text: text
    utils.get_link_to_form = lambda doctype, name, label=None: label or name
    utils.get_url_to_list = lambda doctype: f'/app/{doctype}'
    frappe.utils = utils
    logger_module = ModuleType('frappe.utils.logger')
    logger_module.get_logger = lambda *a, **k: logging.getLogger('zatca-test')
    result = ModuleType('result')
    result.is_ok = lambda r: True

    class FakeZBS:
        @staticmethod
        def for_company(company_id, include_revoked=False, strict=False):
            name = db.get_value(ZBS, {'company': company_id, 'status': 'Active'})
            return db.rows(ZBS, name)[0] if name else None

    zbs_module = ModuleType('ksa_compliance.ksa_compliance.doctype.zatca_business_settings.zatca_business_settings')
    zbs_module.ZATCABusinessSettings = FakeZBS
    modules = {'frappe': frappe, 'frappe.utils': utils, 'frappe.utils.logger': logger_module, 'result': result,
               zbs_module.__name__: zbs_module}
    package = ModuleType('ksa_compliance')
    package.__path__ = [str(PACKAGE)]
    package.logger = logging.getLogger('zatca-test')
    modules['ksa_compliance'] = package
    patcher = mock.patch.dict(sys.modules, modules)
    patcher.start()
    for name in [key for key in sys.modules if key.startswith('ksa_compliance.') and key not in modules]:
        del sys.modules[name]
    return SimpleNamespace(db=db, frappe=frappe, hooks=hooks, functions=functions, FakeZBS=FakeZBS, patcher=patcher)


def _class_function(path, cls, name):
    tree = ast.parse(path.read_text())
    klass = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == cls)
    return next(n for n in klass.body if isinstance(n, ast.FunctionDef) and n.name == name)


def _function(path, name):
    tree = ast.parse(path.read_text())
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def _compile(node, namespace):
    """Compiles one function from the real source into `namespace` (decorators dropped)."""
    node = ast.fix_missing_locations(ast.Module(body=[ast.FunctionDef(
        name=node.name, args=node.args, body=node.body, decorator_list=[], returns=None, type_params=[])],
        type_ignores=[]))
    exec(compile(node, '<k1>', 'exec'), namespace)
    return namespace[node.body[0].name]


class Base(unittest.TestCase):
    def setUp(self):
        self.env = stand_in()
        self.addCleanup(self.env.patcher.stop)
        self.db = self.env.db
        self.db.add('Company', 'Shop Co')
        self.db.add('Company', 'Other Co')

    def unit(self, name, company='Shop Co', status='Active', **values):
        return self.db.add(ZBS, name, company=company, status=status, enable_zatca_integration=1,
                           sync_with_zatca=values.pop('mode', 'Live'), sending_paused=values.pop('paused', 0), **values)

    def invoice(self, name, doctype='Sales Invoice', company='Shop Co', **values):
        return self.db.add(doctype, name, doctype=doctype, company=company, **values)

    def siaf(self, name, invoice, unit=None, doctype='Sales Invoice', **values):
        return self.db.add(SIAF, name, invoice_doctype=doctype, sales_invoice=invoice, business_settings=unit,
                           **values)

    def hook(self, path, answer):
        self.env.functions[path] = answer if callable(answer) else (lambda invoice: answer)
        self.env.hooks.setdefault('zatca_unit_for_invoice', []).append(path)


class Resolver(Base):
    """ksa_compliance/zatca_unit.py, run as it is."""

    def setUp(self):
        super().setUp()
        self.zu = importlib.import_module('ksa_compliance.zatca_unit')

    def chosen(self, name, doctype='Sales Invoice', company='Shop Co', invoice=None):
        return self.zu.chosen_unit(doctype, name, company, invoice)

    def test_one_unit_nothing_chosen_the_company_s_unit_as_before(self):
        self.unit('SHOP-1')
        self.invoice('SINV-1')
        self.assertIsNone(self.chosen('SINV-1'))  # for_invoice then takes for_company: the one unit

    def test_a_prepared_invoice_keeps_its_stored_unit_whatever_a_till_says_now(self):
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.invoice('SINV-1')
        self.siaf('SINV-1-AF-1', 'SINV-1', 'REST-1')
        self.hook('business.till_unit', 'SHOP-1')
        self.assertEqual(self.chosen('SINV-1'), 'REST-1')
        self.assertEqual(self.zu.stored_unit('Sales Invoice', 'SINV-1'), 'REST-1')

    def test_the_newest_additional_fields_carry_the_unit(self):
        self.unit('REST-1')
        self.invoice('SINV-1')
        self.siaf('SINV-1-AF-1', 'SINV-1', None)  # made before the unit was stored (the patch left it empty)
        self.siaf('SINV-1-AF-2', 'SINV-1', 'REST-1')
        self.assertEqual(self.chosen('SINV-1'), 'REST-1')

    def test_a_pos_invoice_and_a_sales_invoice_of_one_name_are_apart(self):
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.invoice('INV-1', doctype='POS Invoice')
        self.siaf('INV-1-AF-1', 'INV-1', 'REST-1', doctype='POS Invoice')
        self.assertEqual(self.chosen('INV-1', doctype='POS Invoice'), 'REST-1')
        self.assertIsNone(self.chosen('INV-1', doctype='Sales Invoice'))

    def test_a_stored_unit_no_longer_active_falls_back_to_the_company_as_before(self):
        # K's Revoke then Create New: today every later step takes the company's new unit; it still does
        self.unit('SHOP-OLD', status='Revoked')
        self.unit('SHOP-NEW')
        self.invoice('SINV-1')
        self.siaf('SINV-1-AF-1', 'SINV-1', 'SHOP-OLD')
        self.hook('business.till_unit', 'SHOP-NEW')
        self.assertIsNone(self.chosen('SINV-1'))

    def test_a_credit_note_is_signed_by_its_original_s_unit(self):
        # Dot, 13 Dec: a restaurant return of a sale the old unit signed is signed by the old unit, whatever its till
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.invoice('SINV-1')
        self.siaf('SINV-1-AF-1', 'SINV-1', 'SHOP-1')
        note = self.invoice('SINV-RET-1', is_return=1, return_against='SINV-1')
        self.hook('business.till_unit', 'REST-1')
        self.assertEqual(self.chosen('SINV-RET-1'), 'SHOP-1')
        self.assertEqual(self.chosen('SINV-RET-1', invoice=note), 'SHOP-1')
        # and once prepared, its own stored unit (the same) is what every later step reads
        self.siaf('SINV-RET-1-AF-1', 'SINV-RET-1', 'SHOP-1')
        self.assertEqual(self.chosen('SINV-RET-1'), 'SHOP-1')

    def test_a_pos_credit_note_too(self):
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.invoice('POS-1', doctype='POS Invoice')
        self.siaf('POS-1-AF-1', 'POS-1', 'REST-1', doctype='POS Invoice')
        self.invoice('POS-RET-1', doctype='POS Invoice', is_return=1, return_against='POS-1')
        self.hook('business.till_unit', 'SHOP-1')
        self.assertEqual(self.chosen('POS-RET-1', doctype='POS Invoice'), 'REST-1')

    def test_a_credit_note_of_an_original_whose_unit_was_revoked_falls_back_to_the_company(self):
        self.unit('SHOP-OLD', status='Revoked')
        self.unit('SHOP-NEW')
        self.invoice('SINV-1')
        self.siaf('SINV-1-AF-1', 'SINV-1', 'SHOP-OLD')
        self.invoice('SINV-RET-1', is_return=1, return_against='SINV-1')
        self.hook('business.till_unit', 'SHOP-NEW')
        self.assertIsNone(self.chosen('SINV-RET-1'))

    def test_a_credit_note_of_an_unprepared_original_follows_the_hook(self):
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.invoice('SINV-1')  # e.g. before e-invoicing started: no additional fields
        self.invoice('SINV-RET-1', is_return=1, return_against='SINV-1')
        self.hook('business.till_unit', 'REST-1')
        self.assertEqual(self.chosen('SINV-RET-1'), 'REST-1')

    def test_a_debit_note_is_not_held_to_its_original(self):
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.invoice('SINV-1')
        self.siaf('SINV-1-AF-1', 'SINV-1', 'SHOP-1')
        self.invoice('SINV-DN-1', is_debit_note=1, return_against='SINV-1')
        self.assertIsNone(self.chosen('SINV-DN-1'))

    def test_a_payment_entry_has_no_original(self):
        self.unit('SHOP-1')
        self.invoice('PE-1', doctype='Payment Entry')
        self.assertIsNone(self.chosen('PE-1', doctype='Payment Entry'))

    def test_another_app_chooses_a_new_invoice_s_unit_and_gets_the_invoice(self):
        self.unit('SHOP-1')
        self.unit('REST-1')
        seen = []
        self.hook('business.till_unit', lambda invoice: seen.append(invoice.name) or 'REST-1')
        self.invoice('SINV-1', pos_profile='Restaurant till')
        self.assertEqual(self.chosen('SINV-1'), 'REST-1')
        self.assertEqual(seen, ['SINV-1'])
        # at validate the invoice may not be saved: the document given is used
        draft = Dict(doctype='Sales Invoice', name='new-sales-invoice-1', company='Shop Co')
        self.assertEqual(self.chosen('new-sales-invoice-1', invoice=draft), 'REST-1')

    def test_the_last_app_that_answers_wins(self):
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.invoice('SINV-1')
        self.hook('first.app', 'SHOP-1')
        self.hook('last.app', 'REST-1')
        self.assertEqual(self.chosen('SINV-1'), 'REST-1')
        self.env.hooks['zatca_unit_for_invoice'] = ['first.app', 'quiet.app']
        self.env.functions['quiet.app'] = lambda invoice: None
        self.assertEqual(self.chosen('SINV-1'), 'SHOP-1')

    def test_a_hook_answer_that_is_not_an_active_unit_of_the_company_is_refused(self):
        self.unit('SHOP-1')
        self.unit('REST-OLD', status='Revoked')
        self.unit('OTHER-1', company='Other Co')
        self.invoice('SINV-1')
        for bad in ('REST-OLD', 'OTHER-1', 'NO-SUCH-UNIT'):
            self.env.hooks.clear()
            self.hook('business.till_unit', bad)
            with self.assertRaises(ValidationError, msg=bad):
                self.chosen('SINV-1')

    def test_no_hook_no_document_loaded(self):
        self.unit('SHOP-1')
        self.invoice('SINV-1')
        with mock.patch.object(self.env.frappe, 'get_doc', side_effect=AssertionError('loaded')):
            self.assertIsNone(self.chosen('SINV-1'))


class ForInvoice(Base):
    """ZATCABusinessSettings.for_invoice compiled from its source over the stand-in."""

    def setUp(self):
        super().setUp()
        zu = importlib.import_module('ksa_compliance.zatca_unit')
        namespace = {'frappe': self.env.frappe, 'cast': lambda t, v: v, 'ZATCABusinessSettings': self.env.FakeZBS,
                     'Literal': Literal, 'Optional': Optional}
        sys.modules['ksa_compliance.zatca_unit'] = zu
        self.for_invoice = _compile(_class_function(ZBS_PY, 'ZATCABusinessSettings', 'for_invoice'), namespace)

    def test_one_unit_every_invoice_gets_it(self):
        self.unit('SHOP-1')
        self.invoice('SINV-1')
        self.siaf('SINV-1-AF-1', 'SINV-1', 'SHOP-1')
        self.invoice('SINV-2')
        self.invoice('SINV-RET-1', is_return=1, return_against='SINV-1')
        for name in ('SINV-1', 'SINV-2', 'SINV-RET-1'):
            self.assertEqual(self.for_invoice(name, 'Sales Invoice').name, 'SHOP-1', name)

    def test_the_stored_unit_and_the_original_s_win_over_the_company_s(self):
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.invoice('SINV-1')
        self.siaf('SINV-1-AF-1', 'SINV-1', 'REST-1')
        self.invoice('SINV-RET-1', is_return=1, return_against='SINV-1')
        self.assertEqual(self.for_invoice('SINV-1', 'Sales Invoice').name, 'REST-1')
        self.assertEqual(self.for_invoice('SINV-RET-1', 'Sales Invoice').name, 'REST-1')

    def test_no_company_no_unit(self):
        self.unit('SHOP-1')
        self.assertIsNone(self.for_invoice('NO-SUCH', 'Sales Invoice'))

    def test_a_document_not_saved_yet(self):
        self.unit('SHOP-1')
        draft = Dict(doctype='Sales Invoice', name='new-sales-invoice-1', company='Shop Co')
        self.assertEqual(self.for_invoice(draft.name, 'Sales Invoice', invoice=draft).name, 'SHOP-1')


class SigningUnit(Base):
    """The additional fields' use_unit and _signing_unit, compiled from their source."""

    def setUp(self):
        super().setUp()
        self.calls = []

        class Settings:
            @staticmethod
            def for_invoice(invoice, doctype, invoice_doc=None):
                self.calls.append(invoice)
                return self.db.rows(ZBS, 'SHOP-1')[0]

        def fthrow(msg, *a, **k):
            raise ValidationError(msg)

        namespace = {'frappe': self.env.frappe, 'cast': lambda t, v: v, 'ZATCABusinessSettings': Settings,
                     'fthrow': fthrow, 'Optional': Optional, '_': lambda text: text}
        use_unit = _compile(_class_function(SIAF_PY, 'SalesInvoiceAdditionalFields', 'use_unit'), namespace)
        signing = _compile(_class_function(SIAF_PY, 'SalesInvoiceAdditionalFields', '_signing_unit'), namespace)
        self.Doc = type('Doc', (), {'use_unit': use_unit, '_signing_unit': signing})
        self.unit('SHOP-1')
        self.unit('REST-1')
        self.unit('OTHER-1', company='Other Co')

    def doc(self, **values):
        doc = self.Doc()
        doc.flags = Dict()
        doc.sales_invoice, doc.invoice_doctype, doc.business_settings = 'SINV-1', 'Sales Invoice', None
        for key, value in values.items():
            setattr(doc, key, value)
        return doc

    def test_the_unit_given_by_the_submit_hook_is_signed_with_and_stored(self):
        doc = self.doc()
        doc.use_unit(self.db.rows(ZBS, 'REST-1')[0])
        self.assertEqual(doc._signing_unit('Shop Co').name, 'REST-1')
        self.assertEqual(doc.business_settings, 'REST-1')
        self.assertEqual(self.calls, [])

    def test_without_one_it_resolves_and_stores_what_it_got(self):
        doc = self.doc()
        self.assertEqual(doc._signing_unit('Shop Co').name, 'SHOP-1')
        self.assertEqual(doc.business_settings, 'SHOP-1')
        self.assertEqual(doc.flags.zatca_unit.name, 'SHOP-1')

    def test_a_stored_name_is_read_back(self):
        doc = self.doc(business_settings='REST-1')
        self.assertEqual(doc._signing_unit('Shop Co').name, 'REST-1')
        self.assertEqual(self.calls, [])

    def test_a_unit_of_another_company_is_refused(self):
        doc = self.doc()
        doc.use_unit(self.db.rows(ZBS, 'OTHER-1')[0])
        with self.assertRaises(ValidationError):
            doc._signing_unit('Shop Co')


class OneUnitAsBefore(Base):
    """The sending runs' mode and pause, zatca_sending.ModeResolver as it is. Passes on zerone/main too: a row with no
    stored unit, or with the company's one unit stored, gets the company's mode and pause."""

    def setUp(self):
        super().setUp()
        self.sending = importlib.import_module('ksa_compliance.zatca_sending')
        self.unit('SHOP-1', mode='Every 24 hours')
        self.invoice('SINV-1', posting_date=None, posting_time=None)

    def row(self, unit=None):
        return Dict(invoice_doctype='Sales Invoice', sales_invoice='SINV-1', business_settings=unit)

    def test_mode_and_pause(self):
        for unit in (None, 'SHOP-1'):
            resolver = self.sending.ModeResolver()
            self.assertEqual(resolver.mode(self.row(unit)), 'Every 24 hours', unit)
            self.assertFalse(resolver.paused(self.row(unit)), unit)
        self.db.rows(ZBS, 'SHOP-1')[0].sending_paused = 1
        for unit in (None, 'SHOP-1'):
            self.assertTrue(self.sending.ModeResolver().paused(self.row(unit)), unit)


class TwoUnitsSendApart(Base):
    """With a second unit, a row is sent under its own unit's mode and pause."""

    def setUp(self):
        super().setUp()
        self.sending = importlib.import_module('ksa_compliance.zatca_sending')
        self.unit('SHOP-1', mode='Every 24 hours')
        self.unit('REST-1', mode='Live', paused=1)
        self.unit('SHOP-OLD', status='Revoked', mode='Batches')
        self.unit('OTHER-1', company='Other Co', mode='Batches')
        self.invoice('SINV-1', posting_date=None, posting_time=None)

    def row(self, unit):
        return Dict(invoice_doctype='Sales Invoice', sales_invoice='SINV-1', business_settings=unit)

    def test_the_stored_unit_s_mode_and_pause(self):
        resolver = self.sending.ModeResolver()
        with mock.patch.object(self.env.FakeZBS, 'for_company', return_value=self.db.rows(ZBS, 'SHOP-1')[0]):
            self.assertEqual(resolver.mode(self.row('REST-1')), 'Live')
            self.assertTrue(resolver.paused(self.row('REST-1')))
            self.assertEqual(resolver.mode(self.row('SHOP-1')), 'Every 24 hours')
            self.assertFalse(resolver.paused(self.row('SHOP-1')))

    def test_a_revoked_or_foreign_unit_on_the_row_is_the_company_s(self):
        resolver = self.sending.ModeResolver()
        with mock.patch.object(self.env.FakeZBS, 'for_company', return_value=self.db.rows(ZBS, 'SHOP-1')[0]):
            for unit in ('SHOP-OLD', 'OTHER-1'):
                self.assertEqual(resolver.mode(self.row(unit)), 'Every 24 hours', unit)


class TheStepsReadTheStoredUnit(unittest.TestCase):
    """Read from the source: each step after the invoice is prepared reads the unit stored on it."""

    def source(self, path, name, cls=None):
        node = _class_function(path, cls, name) if cls else _function(path, name)
        return ast.unparse(node)

    def test_prepare_signs_with_the_unit_it_stores(self):
        before_insert = self.source(SIAF_PY, 'before_insert', 'SalesInvoiceAdditionalFields')
        self.assertIn('self._signing_unit(sales_invoice.company)', before_insert)
        self.assertNotIn('ZATCABusinessSettings.for_invoice', before_insert)
        self.assertIn('self._signing_unit()', self.source(SIAF_PY, '_precomputed_invoice_type_transaction',
                                                          'SalesInvoiceAdditionalFields'))
        einvoice = self.source(PACKAGE / 'output_models' / 'e_invoice_output_model.py', '__init__', 'Einvoice')
        self.assertIn("sales_invoice_additional_fields_doc.flags.get('zatca_unit')", einvoice)

    def test_the_counter_is_the_signing_unit_s(self):
        prepare = self.source(SIAF_PY, '_prepare_for_zatca', 'SalesInvoiceAdditionalFields')
        self.assertIn("{'business_settings_reference': settings.name}", prepare)
        self.assertIn('for_update=True', prepare)

    def test_send_and_resend(self):
        submit = self.source(SIAF_PY, 'submit_to_zatca', 'SalesInvoiceAdditionalFields')
        self.assertIn("self.flags.get('zatca_unit') or ZATCABusinessSettings.for_invoice(", submit)
        fix = self.source(SIAF_PY, 'fix_rejection')
        self.assertIn('new_siaf.use_unit(settings)', fix)
        self.assertLess(fix.index('new_siaf.use_unit(settings)'), fix.index('new_siaf.insert('))
        for name in ('check_pdf_a3b_support', 'download_zatca_pdf'):
            self.assertIn('ZATCABusinessSettings.for_invoice(siaf.sales_invoice', self.source(SIAF_PY, name))

    def test_the_sending_runs_read_the_row_s_unit(self):
        query = self.source(PACKAGE / 'background_jobs.py', 'build_query')
        self.assertIn('doctype.business_settings', query)
        # The 24 hour alert: its rows come from the query it shares with the not-cleared alert, whose select carries
        # the stored unit, and the run reads each row's mode through it (ModeResolver.unit reads row.business_settings).
        sending = PACKAGE / 'zatca_sending.py'
        self.assertIn('_find_not_alerted(', self.source(sending, 'find_near_deadline'))
        shared = self.source(sending, '_find_not_alerted')
        start = shared.index('select siaf.')
        self.assertIn('siaf.business_settings', shared[start:shared.index(' from ', start)])
        run = self.source(sending, 'alert_near_reporting_limit')
        self.assertIn('find_near_deadline(now)', run)
        self.assertIn('resolver.mode(row)', run)
        self.assertIn("row.get('business_settings')", self.source(sending, 'unit', 'ModeResolver'))

    def test_the_submit_hooks_store_the_unit_they_chose(self):
        for path, name, made in (
            (PACKAGE / 'standard_doctypes' / 'sales_invoice.py', 'create_sales_invoice_additional_fields_doctype',
             'si_additional_fields_doc'),
            (PACKAGE / 'standard_doctypes' / 'payment_entry' / 'payment_entry.py',
             'create_prepayment_invoice_additional_fields_doctype', 'prepayment_additional_fields_doc'),
        ):
            code = self.source(path, name)
            self.assertIn('ZATCABusinessSettings.for_invoice(self.name, self.doctype, invoice=self)', code, name)
            self.assertIn(f'{made}.use_unit(settings)', code, name)
            self.assertLess(code.index(f'{made}.use_unit(settings)'), code.index(f'{made}.insert('), name)

    def test_validate_asks_the_invoice_s_unit(self):
        code = self.source(PACKAGE / 'standard_doctypes' / 'sales_invoice.py', 'validate_sales_invoice')
        self.assertNotIn('ZATCABusinessSettings.for_company(', code)
        self.assertIn('ZATCABusinessSettings.for_invoice(self.name, self.doctype, invoice=self)', code)

    def test_print_reads_the_stored_unit(self):
        code = self.source(PACKAGE / 'jinja.py', 'get_phase_2_print_format_details')
        self.assertIn('zatca_unit.stored_unit(sales_invoice.doctype, sales_invoice.name)', code)

    def test_compliance_checks_sign_and_count_on_the_unit_checked(self):
        path = PACKAGE / 'compliance_checks.py'
        check = self.source(path, '_check_invoice_compliance')
        self.assertIn('si_additional_fields_doc.use_unit(settings)', check)
        self.assertLess(check.index('use_unit(settings)'), check.index('si_additional_fields_doc.insert('))
        per_type = self.source(path, '_perform_compliance_for_invoice_type')
        self.assertEqual(per_type.count('_check_invoice_compliance('), 3)
        self.assertEqual(per_type.count(', settings)'), 3)

    def test_the_field_is_stored_hidden_and_never_copied(self):
        import json

        meta = json.loads(SIAF_PY.with_suffix('.json').read_text())
        field = next(f for f in meta['fields'] if f['fieldname'] == 'business_settings')
        self.assertEqual((field['fieldtype'], field['options']), ('Link', ZBS))
        self.assertEqual((field.get('read_only'), field.get('hidden'), field.get('no_copy')), (1, 1, 1))
        self.assertIn('business_settings', meta['field_order'])


class Patch(Base):
    """The patch fills only the new column, only where empty, only rows the company's one Active unit made."""

    def setUp(self):
        super().setUp()
        self.sql = []
        self.env.frappe.db.sql = lambda query, values=None, **k: self.sql.append((query, values))
        self.env.frappe.get_all = lambda doctype, filters=None, fields=None, **k: self.db.rows(doctype, filters)
        self.patch = importlib.import_module('ksa_compliance.patches._2026_12_13_store_signing_unit')
        path = PACKAGE / 'patches.txt'
        self.assertIn('ksa_compliance.patches._2026_12_13_store_signing_unit', path.read_text().split('\n'))

    def test_only_the_unit_column_of_rows_its_unit_made(self):
        self.unit('SHOP-1', creation=100)
        self.unit('SHOP-OLD', status='Revoked', creation=1)
        self.patch.execute()
        self.assertEqual(len(self.sql), 3)  # Sales Invoice, POS Invoice, Payment Entry
        for query, values in self.sql:
            sets = query.lower().split(' set ', 1)[1].split(' where ', 1)[0]
            self.assertEqual(sets.split(), ['siaf.business_settings', '=', '%(unit)s'])
            self.assertIn("ifnull(siaf.business_settings, '') = ''", query)
            self.assertIn('siaf.creation >= %(since)s', query)
            self.assertEqual((values['unit'], values['company'], values['since']), ('SHOP-1', 'Shop Co', 100))
        for word in ('invoice_xml', 'invoice_hash', 'previous_invoice_hash', 'invoice_counter', 'integration_status',
                     'modified', 'qr_code'):
            self.assertFalse(any(word in q for q, _ in self.sql), word)

    def test_a_company_with_none_or_two_active_units_is_left_as_it_was(self):
        self.unit('A-1', company='Other Co')
        self.unit('A-2', company='Other Co')
        self.unit('SHOP-OLD', status='Revoked')
        self.patch.execute()
        self.assertEqual(self.sql, [])


if __name__ == '__main__':
    unittest.main()
