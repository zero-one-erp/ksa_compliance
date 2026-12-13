"""No bench needed: one Active ZATCA Business Settings (one signing unit) per company.

A sale finds its unit by company alone (ZATCABusinessSettings.for_company), so two Active units for one company would
sign invoices on either one and break both counter/previous-hash chains. The real zatca_business_settings.py runs here
over a small stand-in for Frappe (a list of rows); the site test is ksa_compliance/test_zerone_one_active_unit.py.
"""
import csv
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest import mock

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'
DOCTYPE_DIR = PACKAGE / 'ksa_compliance' / 'doctype' / 'zatca_business_settings'
ZBS = 'ZATCA Business Settings'


class Thrown(Exception):
    pass


class Document:
    def __init__(self, **values):
        self.__dict__.update(values)


def _matches(row, filters):
    for key, want in filters.items():
        if isinstance(want, (list, tuple)):
            op, value = want
            if op == '!=' and row.get(key) == value:
                return False
            if op != '!=':
                raise AssertionError(f'unexpected filter {want!r}')
        elif row.get(key) != want:
            return False
    return True


class FakeSite:
    """The ZATCA Business Settings rows of one site, and every call made on it."""

    def __init__(self, rows, committed_since=()):
        # ``rows`` is the snapshot a plain read sees (MariaDB REPEATABLE READ); ``committed_since`` are rows another
        # save committed after it, seen only by a locking read (FOR UPDATE).
        self.rows = [dict(r) for r in rows]
        self.later = [dict(r) for r in committed_since]
        self.calls = []

    def get_values(self, doctype, filters=None, fieldname='name', for_update=False, **kwargs):
        self.calls.append(('get_values', doctype, filters, for_update))
        assert doctype == ZBS and fieldname == 'name', (doctype, fieldname)
        seen = self.rows + self.later if for_update else self.rows
        return [(name,) for name in sorted(r['name'] for r in seen if _matches(r, filters or {}))]

    def get_all(self, doctype, filters=None, pluck=None, limit=None, order_by=None, **kwargs):
        self.calls.append(('get_all', doctype, filters))
        assert doctype == ZBS and pluck == 'name', (doctype, pluck)
        names = sorted(r['name'] for r in self.rows if _matches(r, filters or {}))
        return names[:limit] if limit else names

    def get_value(self, doctype, name=None, fieldname=None, filters=None, for_update=False, order_by=None, **kwargs):
        self.calls.append(('get_value', doctype, name, filters, for_update))
        if doctype == 'Company':
            return name
        filters = filters if filters is not None else name
        found = [r for r in self.rows if _matches(r, filters)]
        if order_by == 'modified desc':
            found.sort(key=lambda r: r.get('modified', ''), reverse=True)
        return found[0]['name'] if found else None


def load(site):
    """zatca_business_settings.py, imported afresh over ``site``."""
    frappe = ModuleType('frappe')
    frappe._ = lambda text, *a, **k: text
    frappe.db = SimpleNamespace(get_value=site.get_value, get_values=site.get_values)
    frappe.get_all = site.get_all
    frappe.get_doc = lambda doctype, name: SimpleNamespace(doctype=doctype, name=name)

    def throw(msg, *a, **k):
        raise Thrown(msg)

    frappe.throw = throw
    frappe.whitelist = lambda *a, **k: (lambda fn: fn)
    frappe.only_for = lambda *a, **k: None
    document = ModuleType('frappe.model.document')
    document.Document = Document
    throw_module = ModuleType('ksa_compliance.throw')
    throw_module.fthrow = lambda msg, *a, **k: throw(msg)
    translation = ModuleType('ksa_compliance.translation')
    translation.ft = lambda msg, **k: msg
    modules = {
        'frappe': frappe,
        'frappe.model': ModuleType('frappe.model'),
        'frappe.model.document': document,
        'ksa_compliance.throw': throw_module,
        'ksa_compliance.translation': translation,
    }
    for name in (
        'frappe.utils',
        'erpnext',
        'erpnext.accounts',
        'erpnext.accounts.doctype',
        'erpnext.accounts.doctype.account',
        'erpnext.accounts.doctype.account.account',
        'erpnext.accounts.doctype.item_tax_template',
        'erpnext.accounts.doctype.item_tax_template.item_tax_template',
        'erpnext.accounts.doctype.sales_taxes_and_charges_template',
        'erpnext.accounts.doctype.sales_taxes_and_charges_template.sales_taxes_and_charges_template',
        'erpnext.accounts.doctype.tax_category',
        'erpnext.accounts.doctype.tax_category.tax_category',
        'pypika',
        'pypika.functions',
        'pathvalidate',
        'result',
        'ksa_compliance',
        'ksa_compliance.zatca_api',
        'ksa_compliance.zatca_cli',
        'ksa_compliance.zatca_files',
        'ksa_compliance.invoice',
    ):
        modules[name] = mock.MagicMock(name=name)
    with mock.patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('zbs_under_test', DOCTYPE_DIR / 'zatca_business_settings.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


STORE = {'name': 'Co-SA-SAR-01', 'company': 'Co', 'status': 'Active', 'modified': '2026-12-01'}
OTHER_CO = {'name': 'Other-SA-SAR-01', 'company': 'Other', 'status': 'Active', 'modified': '2026-12-01'}
OLD = {'name': 'Co-SA-SAR-00', 'company': 'Co', 'status': 'Revoked', 'modified': '2026-11-01'}


class TheSecondActiveUnitIsRefused(unittest.TestCase):
    def unit(self, site, **values):
        zbs = load(site)
        values.setdefault('status', 'Active')
        values.setdefault('automatic_vat_account_configuration', 0)
        return zbs.ZATCABusinessSettings(**values)

    def test_a_new_active_unit_beside_an_active_one_is_refused(self):
        site = FakeSite([STORE, OTHER_CO])
        doc = self.unit(site, name='Co-SA-SAR-02', company='Co')
        with self.assertRaises(Thrown) as caught:
            doc.validate()
        self.assertIn('Co-SA-SAR-01', str(caught.exception))
        self.assertIn('Co', str(caught.exception))

    def test_it_is_refused_before_insert_makes_any_tax_account(self):
        site = FakeSite([STORE])
        doc = self.unit(site, name='Co-SA-SAR-02', company='Co', automatic_vat_account_configuration=1)
        doc.create_tax_account = mock.Mock(side_effect=AssertionError('a tax account was made'))
        with self.assertRaises(Thrown):
            doc.before_insert()

    def test_turning_a_revoked_unit_active_again_is_refused(self):
        site = FakeSite([STORE, OLD])
        with self.assertRaises(Thrown):
            self.unit(site, **OLD | {'status': 'Active'}).validate()

    def test_the_company_row_is_locked_before_the_check(self):
        # Two saves at once must not both see «no other Active unit».
        site = FakeSite([])
        self.unit(site, name='Co-SA-SAR-01', company='Co').validate()
        lock = [i for i, c in enumerate(site.calls) if c[:3] == ('get_value', 'Company', 'Co') and c[4]]
        check = [i for i, c in enumerate(site.calls) if c[:2] == ('get_values', ZBS) and c[3]]
        self.assertTrue(lock and check and lock[0] < check[0], site.calls)

    def test_a_unit_committed_while_this_save_waited_on_the_lock_is_seen(self):
        # Save B waited on the company lock while save A committed Co-SA-SAR-01; B's snapshot is older than that.
        # Only a locking read sees A's row (review of #20, round 1).
        site = FakeSite([OTHER_CO], committed_since=[STORE])
        with self.assertRaises(Thrown) as caught:
            self.unit(site, name='Co-SA-SAR-02', company='Co').validate()
        self.assertIn('Co-SA-SAR-01', str(caught.exception))

    def test_what_still_saves(self):
        cases = {
            'the first unit of a company': ([OTHER_CO], dict(name='Co-SA-SAR-01', company='Co')),
            'the one Active unit saved again': ([STORE], STORE),
            'a new unit after the old one was revoked (Revoke, then Create New)': (
                [OLD],
                dict(name='Co-SA-SAR-01', company='Co'),
            ),
            'a revoked unit saved while another is Active': ([STORE, OLD], OLD),
        }
        for what, (rows, values) in cases.items():
            with self.subTest(what):
                site = FakeSite(rows)
                doc = self.unit(site, **values)
                doc.validate()
                doc.before_insert()

    def test_create_new_starts_active_so_the_old_one_must_be_revoked_first(self):
        # create_business_settings maps the old unit's fields; status is no_copy, so the new one takes the default.
        meta = json.loads((DOCTYPE_DIR / 'zatca_business_settings.json').read_text())
        fields = {f['fieldname']: f for f in meta['fields']}
        self.assertEqual(fields['status'].get('default'), 'Active')
        self.assertEqual(fields['status'].get('no_copy'), 1)


class ForCompanyFailsLoudly(unittest.TestCase):
    def test_two_active_units_stop_the_signing(self):
        site = FakeSite([STORE, STORE | {'name': 'Co-SA-SAR-02'}])
        with self.assertRaises(Thrown) as caught:
            load(site).ZATCABusinessSettings.for_company('Co')
        self.assertIn('Co-SA-SAR-01', str(caught.exception))
        self.assertIn('Co-SA-SAR-02', str(caught.exception))

    def test_one_active_unit_is_returned(self):
        site = FakeSite([STORE, OLD, OTHER_CO])
        self.assertEqual(load(site).ZATCABusinessSettings.for_company('Co').name, 'Co-SA-SAR-01')

    def test_no_active_unit_is_unchanged(self):
        site = FakeSite([OLD, OLD | {'name': 'Co-SA-SAR-X', 'modified': '2026-10-01'}])
        zbs = load(site).ZATCABusinessSettings
        self.assertIsNone(zbs.for_company('Co'))
        self.assertEqual(zbs.for_company('Co', include_revoked=True).name, 'Co-SA-SAR-00')


class TheMessagesHaveArabic(unittest.TestCase):
    def test_both_messages_are_in_ar_csv(self):
        with open(PACKAGE / 'translations' / 'ar.csv', newline='', encoding='utf-8') as f:
            arabic = {row[0]: row[1] for row in csv.reader(f) if len(row) >= 2}
        for key in ('ONE_ACTIVE_UNIT', 'TWO_ACTIVE_UNITS'):
            with self.subTest(key):
                module = load(FakeSite([]))
                message = getattr(module, key)
                self.assertIn(message, arabic)
                self.assertRegex(arabic[message], '[؀-ۿ]')
                for placeholder in ('{0}', '{1}'):
                    self.assertIn(placeholder, arabic[message])


if __name__ == '__main__':
    unittest.main()
