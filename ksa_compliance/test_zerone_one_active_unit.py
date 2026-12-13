"""One Active ZATCA Business Settings (one signing unit) per company, on a site: a second one is refused on insert and
on a change to Active, and a sale's lookup refuses to pick when two are Active anyway. No bench needed for the same
rules: tests/test_zerone_one_active_unit.py."""

import frappe

from ksa_compliance.ksa_compliance.doctype.zatca_business_settings.zatca_business_settings import (
    ZATCABusinessSettings,
)
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

ZBS = 'ZATCA Business Settings'
COMPANY = '_K0 Company'


def _row(name, status='Active', company=COMPANY):
    """A unit written straight to the table, as an older site might already hold it."""
    doc = frappe.new_doc(ZBS)
    doc.name, doc.company, doc.status = name, company, status
    doc.db_insert()


def _unchecked(doc):
    doc.flags.ignore_permissions = doc.flags.ignore_mandatory = doc.flags.ignore_links = True
    return doc


class TestOneActiveUnit(ZeroneSiteTestCase):
    def test_a_second_active_unit_is_refused_on_insert(self):
        _row('_K0-ZBS-1')
        doc = _unchecked(frappe.new_doc(ZBS))
        doc.company, doc.automatic_vat_account_configuration = COMPANY, 0
        with self.assertRaisesRegex(frappe.ValidationError, '_K0-ZBS-1'):
            doc.insert()
        self.assertEqual(frappe.get_all(ZBS, filters={'company': COMPANY}, pluck='name'), ['_K0-ZBS-1'])

    def test_a_revoked_unit_cannot_be_made_active_beside_another(self):
        _row('_K0-ZBS-1')
        _row('_K0-ZBS-0', status='Revoked')
        doc = _unchecked(frappe.get_doc(ZBS, '_K0-ZBS-0'))
        doc.status = 'Active'
        with self.assertRaisesRegex(frappe.ValidationError, '_K0-ZBS-1'):
            doc.save()

    def test_revoke_then_create_new_still_passes(self):
        _row('_K0-ZBS-0')
        frappe.db.set_value(ZBS, '_K0-ZBS-0', 'status', 'Revoked')  # what revoke_business_settings writes
        doc = frappe.new_doc(ZBS)
        doc.name, doc.company = '_K0-ZBS-1', COMPANY
        self.assertEqual(doc.status, 'Active')
        doc.run_method('validate')  # no error

    def test_the_one_active_unit_saves_again(self):
        _row('_K0-ZBS-1')
        frappe.get_doc(ZBS, '_K0-ZBS-1').run_method('validate')  # no error

    def test_the_lookup_refuses_two_active_units(self):
        _row('_K0-ZBS-1')
        self.assertEqual(ZATCABusinessSettings.for_company(COMPANY).name, '_K0-ZBS-1')
        _row('_K0-ZBS-2')
        with self.assertRaisesRegex(frappe.ValidationError, '_K0-ZBS-2'):
            ZATCABusinessSettings.for_company(COMPANY)
