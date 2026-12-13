"""K1 (R-07 c) on a site: the signing unit stored on the additional fields, the patch that stores it for rows made
before, and the steps that read it back. Rows are written with db_insert (no signing, no ZATCA call); a second
Active unit of one company is written the same way, as K2 will allow. The stand-in run is
tests/test_zerone_zatca_unit.py."""

import datetime

import frappe

from ksa_compliance import zatca_sending
from ksa_compliance.ksa_compliance.doctype.zatca_business_settings.zatca_business_settings import ZATCABusinessSettings
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

SIAF = 'Sales Invoice Additional Fields'
COMPANY = '_ZU Company'
EARLIER = datetime.datetime(2026, 1, 1)


def _unit(name, status='Active', mode='Batches', created=EARLIER):
    doc = frappe.new_doc('ZATCA Business Settings')
    doc.name, doc.company, doc.status, doc.enable_zatca_integration, doc.sync_with_zatca = (
        name, COMPANY, status, 1, mode)
    doc.creation = doc.modified = created
    doc.db_insert()


def _invoice(name, **values):
    doc = frappe.new_doc('Sales Invoice')
    doc.name, doc.company, doc.customer, doc.docstatus, doc.currency = name, COMPANY, '_ZU Customer', 1, 'SAR'
    doc.posting_date, doc.posting_time = datetime.date(2026, 12, 13), datetime.time(10)
    doc.update(values)
    doc.db_insert()


def _siaf(name, invoice, unit=None, **values):
    doc = frappe.new_doc(SIAF)
    doc.name, doc.sales_invoice, doc.invoice_doctype, doc.business_settings = name, invoice, 'Sales Invoice', unit
    doc.integration_status, doc.is_latest, doc.invoice_type_transaction = 'Ready For Batch', 1, '0200000'
    doc.update(values)
    doc.db_insert()


class TestStoredUnit(ZeroneSiteTestCase):
    def test_the_patch_writes_the_unit_and_nothing_else(self):
        from ksa_compliance.patches import _2026_12_13_store_signing_unit as patch

        _unit('_ZU-ZBS')
        _invoice('_ZU-INV-1')
        signed = dict(docstatus=1, integration_status='Accepted', invoice_xml='<Invoice/>', invoice_hash='H1',
                      previous_invoice_hash='P0', invoice_counter=7, qr_code='Q', modified=EARLIER)
        _siaf('_ZU-SIAF-1', '_ZU-INV-1', **signed)
        fields = list(signed)
        before = frappe.db.get_value(SIAF, '_ZU-SIAF-1', fields, as_dict=True)
        patch.execute()
        patch.execute()  # runs again harmlessly
        self.assertEqual(frappe.db.get_value(SIAF, '_ZU-SIAF-1', 'business_settings'), '_ZU-ZBS')
        self.assertEqual(frappe.db.get_value(SIAF, '_ZU-SIAF-1', fields, as_dict=True), before)

    def test_rows_made_before_the_unit_or_with_two_units_stay_empty(self):
        from ksa_compliance.patches import _2026_12_13_store_signing_unit as patch

        _unit('_ZU-ZBS', created=datetime.datetime(2026, 6, 1))
        _invoice('_ZU-INV-OLD')
        _siaf('_ZU-SIAF-OLD', '_ZU-INV-OLD', creation=EARLIER)  # made by a unit since revoked
        patch.execute()
        self.assertFalse(frappe.db.get_value(SIAF, '_ZU-SIAF-OLD', 'business_settings'))
        _unit('_ZU-ZBS-2')
        _invoice('_ZU-INV-2')
        _siaf('_ZU-SIAF-2', '_ZU-INV-2')
        patch.execute()
        self.assertFalse(frappe.db.get_value(SIAF, '_ZU-SIAF-2', 'business_settings'))

    def test_every_later_step_reads_the_stored_unit_and_a_credit_note_its_original_s(self):
        _unit('_ZU-SHOP', mode='Every 24 hours')
        _unit('_ZU-REST', mode='Live')
        _invoice('_ZU-INV-1')
        _siaf('_ZU-SIAF-1', '_ZU-INV-1', '_ZU-REST')
        _invoice('_ZU-RET-1', is_return=1, return_against='_ZU-INV-1')
        self.assertEqual(ZATCABusinessSettings.for_invoice('_ZU-INV-1', 'Sales Invoice').name, '_ZU-REST')
        self.assertEqual(ZATCABusinessSettings.for_invoice('_ZU-RET-1', 'Sales Invoice').name, '_ZU-REST')
        row = frappe._dict(invoice_doctype='Sales Invoice', sales_invoice='_ZU-INV-1', business_settings='_ZU-REST')
        self.assertEqual(zatca_sending.ModeResolver().mode(row), 'Live')
        frappe.db.set_value('ZATCA Business Settings', '_ZU-REST', 'status', 'Revoked')
        # a revoked unit: the company's, as before
        self.assertEqual(ZATCABusinessSettings.for_invoice('_ZU-INV-1', 'Sales Invoice').name, '_ZU-SHOP')
