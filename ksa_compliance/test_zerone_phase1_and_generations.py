"""Three provider defects found by the Zero One audit (2026-10-27): the Phase 1 QR's time, a Payment Entry buyer
without an address, and which earlier generation of an invoice's additional fields gives way.

Explicit transactions and fixtures avoid ERPNext's currency-dependent test masters."""

from unittest import TestCase, mock
import uuid

import frappe
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

from ksa_compliance import jinja

DOCTYPE = 'Sales Invoice Additional Fields'


def _site_zone(zone):
    """The site's System Settings zone as Frappe hands it to zatca_clock."""
    return mock.patch('frappe.utils.data.get_system_timezone', return_value=zone)


class TestPhase1Time(TestCase):
    def test_phase1_qr_time_is_saudi_time_without_z(self):
        # D-20261208-1: ZATCA's app shows tag 3's clock as written; a Riyadh 12:00 sale reads 12:00, not 09:00Z.
        with _site_zone('Asia/Riyadh'):
            self.assertEqual(jinja._format_date('2026-10-28', '12:00:00'), '2026-10-28T12:00:00')

    def test_phase1_qr_on_a_site_left_on_another_zone_is_still_saudi_time(self):
        # 23:12 UTC on the 7th (the elet sale) is 02:12 on the 8th in Riyadh; 00:12 in Berlin is 02:12 too.
        with _site_zone('UTC'):
            self.assertEqual(jinja._format_date('2026-12-07', '23:12:00'), '2026-12-08T02:12:00')
        with _site_zone('Europe/Berlin'):
            self.assertEqual(jinja._format_date('2026-12-08', '00:12:00'), '2026-12-08T02:12:00')


class TestIssueDateTime(TestCase):
    """The XML's IssueDate/IssueTime (BR-KSA-70: «hh:mm:ss for time expressed in AST») are Saudi time."""

    def _issue(self, zone, **doc):
        # Through the doctype module, the order the app loads them in: e_invoice_output_model imports it back
        # (a circular import that only works from this side).
        from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields import (
            sales_invoice_additional_fields,
        )

        Einvoice = sales_invoice_additional_fields.Einvoice

        model = Einvoice.__new__(Einvoice)
        model.result = {'invoice': {'id': 'X'}}
        model.sales_invoice_doc = frappe._dict(doc)
        with _site_zone(zone):
            model.set_issue_date_time()
        return model.result['invoice']

    def test_a_riyadh_site_sends_its_posting_time(self):
        invoice = self._issue('Asia/Riyadh', doctype='Sales Invoice', posting_date='2026-12-08', posting_time='2:12:5')
        self.assertEqual((invoice['issue_date'], invoice['issue_time'], invoice['id']), ('2026-12-08', '02:12:05', 'X'))

    def test_another_zone_is_converted_and_the_date_follows(self):
        invoice = self._issue('UTC', doctype='POS Invoice', posting_date='2026-12-07', posting_time='23:12:00.500000')
        self.assertEqual((invoice['issue_date'], invoice['issue_time']), ('2026-12-08', '02:12:00'))

    def test_a_payment_entry_reads_its_custom_posting_time(self):
        invoice = self._issue('Europe/Berlin', doctype='Payment Entry', posting_date='2026-12-08',
                              custom_posting_time='00:12:00')
        self.assertEqual((invoice['issue_date'], invoice['issue_time']), ('2026-12-08', '02:12:00'))

    def test_no_posting_time_writes_no_issue_time(self):
        invoice = self._issue('Asia/Riyadh', doctype='Sales Invoice', posting_date='2026-12-08', posting_time=None)
        self.assertEqual(invoice['issue_date'], '2026-12-08')
        self.assertNotIn('issue_time', invoice)


class TestPhase1AndGenerations(ZeroneSiteTestCase):
    def test_a_payment_entry_customer_without_any_address_on_a_simplified_invoice(self):
        # No primary address and no linked one: a simplified (B2C) document needs none and must not fail.
        siaf = frappe.new_doc(DOCTYPE)
        customer = frappe._dict(name='_no such customer', customer_primary_address=None,
                                custom_vat_registration_number=None, custom_additional_ids=[])
        siaf._set_buyer_details(customer, 'Simplified', frappe._dict(doctype='Payment Entry'))
        self.assertFalse(siaf.get('buyer_street_name'))

    def test_a_new_generation_leaves_another_doctypes_rows_latest(self):
        # A POS Invoice and a Sales Invoice can carry the same name; only the same document's rows give way.
        token = uuid.uuid4().hex
        invoice_name = '_ZERONE-' + token
        pos_name, old_name = '_pos-' + token, '_si-' + token

        def row(name, doctype, latest):
            doc = frappe.new_doc(DOCTYPE)
            doc.name, doc.sales_invoice, doc.invoice_doctype, doc.is_latest = name, invoice_name, doctype, latest
            doc.db_insert()

        row(pos_name, 'POS Invoice', 1)
        row(old_name, 'Sales Invoice', 1)
        new = frappe.new_doc(DOCTYPE)
        new.sales_invoice, new.invoice_doctype, new.precomputed = invoice_name, 'Sales Invoice', 1
        new.before_insert()
        self.assertEqual(frappe.db.get_value(DOCTYPE, pos_name, 'is_latest'), 1)
        self.assertEqual(frappe.db.get_value(DOCTYPE, old_name, 'is_latest'), 0)
