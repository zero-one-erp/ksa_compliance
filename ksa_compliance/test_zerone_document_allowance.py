"""On a site: a document-level discount's reason reaches the AllowanceCharge for a POS Invoice, and the reasons are
matched whatever language ksa_compliance was imported in (ZR-2177, ZR-2178).

The site-free twin (tests/test_zerone_document_allowance.py) checks the amounts to the halala on mixed-rate lines;
this checks the same steps with the site's own Frappe: its documents, its translations. Nothing is saved.
"""
import importlib

import frappe
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase


class TestDocumentAllowanceOnTheSite(ZeroneSiteTestCase):
    def allowance(self, doctype, **values):
        from ksa_compliance.output_models.tax import create_allowance_charge

        doc = frappe.new_doc(doctype)
        doc.update({'discount_amount': 10.0, **values})
        subtotal = frappe._dict(tax_category=frappe._dict(), total_discount=10.0)
        row = create_allowance_charge(doc, frappe._dict(tax_subtotal=[subtotal]))[0]
        return row.allowance_charge_reason, row.allowance_charge_reason_code

    def test_a_pos_invoice_s_bill_discount_carries_its_reason(self):
        field = frappe.get_meta('POS Invoice').has_field('custom_zatca_discount_reason')
        values = {'custom_zatca_discount_reason': 'New outlet discount'} if field else {}
        expected = ('New outlet discount', 66) if field else ('Discount', 95)
        self.assertEqual(self.allowance('POS Invoice', **values), expected)
        self.assertEqual(self.allowance('Sales Invoice', custom_zatca_discount_reason='Special rebate'),
                         ('Special rebate', 100))
        self.assertEqual(self.allowance('Sales Invoice', custom_zatca_discount_reason=''), ('Discount', 95))

    def test_the_reasons_match_when_ksa_compliance_is_imported_in_arabic(self):
        from ksa_compliance import invoice

        previous = getattr(frappe.local, 'lang', 'en')
        self.addCleanup(importlib.reload, invoice)
        self.addCleanup(setattr, frappe.local, 'lang', previous)
        frappe.local.lang = 'ar'
        self.assertNotEqual(frappe._('Discount'), 'Discount', 'the site has ksa_compliance\'s Arabic')
        importlib.reload(invoice)
        self.assertEqual(invoice.get_zatca_discount_reason_by_name('Discount'),
                         invoice.InvoiceDiscountReason('Discount', 95))
        self.assertIn('Special rebate', invoice.get_zatca_invoice_discount_reason_list())
        self.assertEqual(self.allowance('Sales Invoice', custom_zatca_discount_reason='Discount'), ('Discount', 95))
