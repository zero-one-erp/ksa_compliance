"""ZR-2578: an opening invoice, and a note on one, never reaches ZATCA.

Real ERPNext documents on an invented Saudi company with real, active Phase 2 settings, rolled back. The signing CLI
is replaced and every network call is refused and counted: the control invoice shows that a call would be seen.
"""

from unittest import mock

import frappe
import requests
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.utils import add_days, flt

from ksa_compliance import openings, zatca_cli, zatca_sending
from ksa_compliance.background_jobs import sync_e_invoices
from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields import (
    sales_invoice_additional_fields as siaf_module,
)
from ksa_compliance.ksa_compliance.doctype.zatca_business_settings import zatca_business_settings as settings_module
from ksa_compliance.standard_doctypes import sales_invoice as si_hooks
from ksa_compliance.test_zerone_return_reason import FIRST_HASH, REASON, BillCase

SIAF = 'Sales Invoice Additional Fields'
SETTINGS = 'ZATCA Business Settings'
PHASE_1 = 'ZATCA Phase 1 Business Settings'


class OpeningCase(BillCase):
    def setUp(self):
        super().setUp()
        self.calls, self.jobs = [], []

        def refuse(_session, method, url, **_kwargs):
            self.calls.append(url)
            raise requests.ConnectionError('no network in this test')

        signed = zatca_cli.SigningResult(signed_invoice_xml='<Invoice/>', signed_invoice_path='/dev/null',
                                         invoice_hash=FIRST_HASH, qr_code='QR')
        for patch in (
            mock.patch.object(requests.Session, 'request', refuse),
            mock.patch.object(zatca_cli, 'sign_invoice', return_value=signed),
            mock.patch.object(settings_module.ZATCABusinessSettings, 'private_key_path', '/dev/null'),
            mock.patch('frappe.utils.background_jobs.enqueue',
                       side_effect=lambda *a, **kw: self.jobs.append(kw.get('siaf_name'))),
            # The send path commits and rolls back; the test's savepoint must outlive it.
            mock.patch.object(frappe.db, 'commit'),
            mock.patch.object(frappe.db, 'rollback'),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.opening_account = frappe.db.get_value('Account', {'company': self.company, 'account_type': 'Temporary'})

    def phase_2(self, enabled=1):
        settings = frappe.copy_doc(self.settings)      # a new one each time: a refused insert leaves its document spoilt
        settings.update({
            'status': 'Active', 'enable_zatca_integration': enabled, 'sync_with_zatca': 'Batches', 'zatca_cli_path': '/dev/null/cli',
            'type_of_business_transactions': 'Let the system decide (both)', 'security_token': 'x', 'secret': 'x',
            'production_request_id': 'x', 'production_security_token': 'x', 'production_secret': 'x',
        })
        return settings.insert(ignore_permissions=True)

    def phase_1(self):
        return frappe.get_doc({'doctype': PHASE_1, 'company': self.company, 'address': self.settings.company_address,
                               'status': 'Active', 'type_of_transaction': 'Both',
                               'vat_registration_number': '300000000000003'}).insert(ignore_permissions=True)

    def opening(self, taxed=False, rate=15, **values):
        """An opening invoice in draft, as ERPNext's Opening Invoice Creation Tool builds one."""
        doc = frappe.get_doc({
            'doctype': 'Sales Invoice', 'company': self.company, 'customer': self.customer, 'is_opening': 'Yes',
            'currency': 'SAR', 'conversion_rate': 1, 'selling_price_list': self.price_list,
            'price_list_currency': 'SAR', 'plc_conversion_rate': 1, 'disable_rounded_total': 1,
            'cost_center': frappe.get_cached_value('Company', self.company, 'cost_center'),
            'items': [{'item_name': 'Opening', 'description': 'Opening', 'qty': 1, 'conversion_factor': 1,
                       'uom': frappe.db.get_value('Item', self.items['food'], 'stock_uom'), 'rate': 500,
                       'income_account': self.opening_account,
                       'cost_center': frappe.get_cached_value('Company', self.company, 'cost_center')}],
            **values,
        })
        if taxed:
            doc.taxes_and_charges, doc.tax_category = self.tax[0], self.category[0]
            self.add_tax(doc, rate)
        doc.flags.dont_auto_add_taxes = True
        return doc.insert(ignore_permissions=True)

    def add_tax(self, doc, rate=15):
        account = frappe.db.get_value('Sales Taxes and Charges', {'parent': self.tax[0]}, 'account_head')
        doc.append('taxes', {'charge_type': 'On Net Total', 'account_head': account, 'description': 'VAT', 'rate': rate})

    def submitted_opening(self):
        doc = self.opening()
        doc.submit()
        return doc

    def submitted_before_the_lock(self):
        """A taxed opening submitted by a release that let it through."""
        doc = self.opening(taxed=True)
        with mock.patch.object(openings, 'refuse_tax_rows'):
            doc.submit()
        return doc

    def note_on(self, opening, **values):
        note = make_sales_return(opening.name)
        note.custom_return_reason = REASON
        note.update(values)
        note.flags.dont_auto_add_taxes = True
        return note

    def name_the_opening(self, sale, opening):
        """«Is Debit Note» ticked, `opening` chosen, then unticked: ERPNext keeps the link, and `sale` is still a sale."""
        frappe.db.set_value('Sales Invoice', sale.name, 'return_against', opening.name)

    def records(self, name):
        return frappe.db.count(SIAF, {'sales_invoice': name})

    def record_of(self, name, status, docstatus):
        doc = frappe.new_doc(SIAF)
        doc.update({'name': 'ZO-' + name, 'sales_invoice': name, 'invoice_doctype': 'Sales Invoice', 'is_latest': 1,
                    'integration_status': status, 'docstatus': docstatus, 'invoice_type_transaction': '0200000'})
        doc.db_insert()
        return doc.name


class TestSwitchingOn(OpeningCase):
    def test_phase_2_waits_for_the_opening_drafts_and_says_which(self):
        drafts = [self.opening().name, self.opening().name]
        with self.assertRaises(openings.OpeningDraftsLeft) as refused:
            self.phase_2()
        for name in drafts:
            self.assertIn(name, str(refused.exception))
        self.assertIn('2', str(refused.exception))
        for name in drafts:
            frappe.delete_doc('Sales Invoice', name, force=True)
        self.assertTrue(self.phase_2().name)

    def test_switching_an_existing_row_on_is_the_same(self):
        settings = self.phase_2(enabled=0)
        draft = self.opening()
        settings.enable_zatca_integration = 1
        with self.assertRaises(openings.OpeningDraftsLeft):
            settings.save(ignore_permissions=True)
        draft.submit()
        settings = frappe.get_doc(SETTINGS, settings.name)
        settings.enable_zatca_integration = 1
        settings.save(ignore_permissions=True)

    def test_phase_1_waits_too(self):
        self.opening()
        with self.assertRaises(openings.OpeningDraftsLeft):
            self.phase_1()

    def test_a_company_already_on_saves_its_settings_with_a_draft_left(self):
        draft = self.opening()
        with mock.patch.object(openings, 'refuse_drafts'):
            settings = self.phase_2()
        settings.seller_name = 'Another name'
        settings.save(ignore_permissions=True)
        self.assertEqual(frappe.db.get_value('Sales Invoice', draft.name, 'docstatus'), 0)

    def test_an_ordinary_draft_and_another_companys_opening_do_not_count(self):
        self.draft([('food', 1, 32)])
        other = self.opening()
        other.db_set('company', 'Somebody Else Co')
        self.assertTrue(self.phase_2().name)


class TestTaxRows(OpeningCase):
    def test_an_opening_with_a_tax_row_stays_a_draft(self):
        for rate in (15, 0):
            with self.subTest(rate=rate):
                doc = self.opening(taxed=True, rate=rate)
                with self.assertRaises(openings.OpeningNotAnEInvoice):
                    doc.submit()
                self.assertEqual(frappe.db.get_value('Sales Invoice', doc.name, 'docstatus'), 0)

    def test_without_the_tax_row_it_is_submitted(self):
        self.assertEqual(self.submitted_opening().docstatus, 1)

    def test_a_pos_invoice_is_held_to_the_same_rule(self):
        hooks = frappe.get_hooks('doc_events')['POS Invoice']['before_submit']
        self.assertIn('ksa_compliance.openings.refuse_tax_rows', hooks)
        doc = frappe.new_doc('POS Invoice')
        doc.update({'company': self.company, 'is_opening': 'Yes'})
        self.add_tax(doc, 0)
        with self.assertRaises(openings.OpeningNotAnEInvoice):
            openings.refuse_tax_rows(doc)

    def test_with_zatca_off_a_taxed_opening_of_before_can_be_credited(self):
        opening = self.submitted_before_the_lock()
        note = self.note_on(opening).insert(ignore_permissions=True)
        note.submit()
        self.assertEqual(note.docstatus, 1)

    def test_with_zatca_off_a_note_puts_no_tax_on_an_untaxed_opening(self):
        note = self.note_on(self.submitted_opening())
        self.add_tax(note)
        note.insert(ignore_permissions=True)
        with self.assertRaises(openings.OpeningNotAnEInvoice):
            note.submit()


class TestNothingIsSent(OpeningCase):
    def send_everything(self):
        sync_e_invoices()
        sync_e_invoices(companies=[self.company])
        for name in filter(None, self.jobs):
            zatca_sending.send_pending_job(name)

    def test_only_the_control_invoice_tries_to_send(self):
        opening = self.submitted_opening()
        self.phase_2()

        late = None
        with self.assertRaises(openings.OpeningNotAnEInvoice):
            late = self.opening()
        self.assertIsNone(late)
        taxed = self.opening(taxed=True, rate=0)
        with self.assertRaises(openings.OpeningNotAnEInvoice):
            taxed.submit()
        note = self.note_on(opening)
        self.add_tax(note, 0)
        note.insert(ignore_permissions=True)
        with self.assertRaises(openings.OpeningNotAnEInvoice):
            note.submit()

        # Past the checks (a save with ignore_validate), the submit hook still makes no record.
        for doc in (opening, taxed, note):
            si_hooks.create_sales_invoice_additional_fields_doctype(doc, 'on_submit')
            self.assertEqual(self.records(doc.name), 0)
            with self.assertRaises(openings.OpeningNotAnEInvoice):
                siaf_module.SalesInvoiceAdditionalFields.create_for_invoice(doc.name, doc.doctype).insert()
            self.assertEqual(self.records(doc.name), 0)
        with self.assertRaises(frappe.ValidationError):
            zatca_sending.send_now(opening.name)
        self.assertEqual(zatca_sending._due_invoices(self.company, 'Sales Invoice', 10), [])
        self.send_everything()
        self.assertEqual(self.calls, [])

        control = self.sell([('food', 1, 32)])
        self.assertEqual(self.records(control.name), 1)
        self.send_everything()
        self.assertTrue(self.calls)
        self.assertTrue(all('zatca.gov.sa' in url for url in self.calls))

    def test_fix_rejection_makes_no_second_record(self):
        opening = self.submitted_before_the_lock()
        self.phase_2()
        record = self.record_of(opening.name, 'Rejected', 1)
        with self.assertRaises(openings.OpeningNotAnEInvoice):
            siaf_module.fix_rejection(record)
        self.assertEqual(self.records(opening.name), 1)
        self.assertEqual(frappe.db.get_value(SIAF, record, 'is_latest'), 1)

    def test_a_precomputed_record_is_refused_too(self):
        opening = self.submitted_opening()
        self.phase_2()
        doc = siaf_module.SalesInvoiceAdditionalFields.create_for_invoice(opening.name, 'Sales Invoice')
        doc.precomputed = 1
        with self.assertRaises(openings.OpeningNotAnEInvoice):
            doc.insert()

    def test_a_note_that_lost_the_opening_mark_is_still_one(self):
        opening = self.submitted_opening()
        sale = self.sell([('food', 1, 32)])
        self.phase_2()
        unmarked = self.note_on(opening, is_opening='No')
        listed = self.give_back(sale, REASON)
        listed.append('custom_return_against_additional_references', {'sales_invoice': opening.name})
        debit = frappe.new_doc('Sales Invoice')
        debit.update({'company': self.company, 'is_debit_note': 1, 'return_against': opening.name})
        for note in (unmarked, listed, debit):
            self.assertTrue(openings.kept_from_zatca(note))
        self.assertFalse(openings.kept_from_zatca(self.give_back(sale, REASON)))

    def test_the_refusal_names_support_not_a_tax_row_or_a_journal(self):
        opening = self.submitted_opening()
        self.phase_2()
        for make in (self.opening, lambda: self.note_on(opening).insert(ignore_permissions=True)):
            frappe.clear_messages()
            with self.assertRaises(openings.OpeningNotAnEInvoice) as refused:
                make()
            self.assertIn('ZerOne support', str(refused.exception))
            self.assertNotIn('journal', str(refused.exception))
            self.assertNotIn('include tax rate', str(refused.exception))

    def test_an_opening_zatca_already_has_is_credited_as_before(self):
        opening = self.submitted_before_the_lock()
        self.record_of(opening.name, 'Accepted', 1)
        self.phase_2()
        note = self.note_on(opening).insert(ignore_permissions=True)
        note.submit()
        self.assertEqual(self.records(note.name), 1)
        self.assertEqual(openings.held_records(self.company), [])
        self.send_everything()
        self.assertTrue(self.calls)

    def test_a_record_waiting_from_before_is_held_and_listed_not_changed(self):
        waiting = {status: self.submitted_before_the_lock() for status in ('Ready For Batch', 'Resend')}
        records = {status: self.record_of(doc.name, status, 0) for status, doc in waiting.items()}
        settings = self.phase_2()
        before = [frappe.get_doc(SIAF, name).as_dict() for name in records.values()]

        self.send_everything()
        for status, record in records.items():
            self.assertEqual(zatca_sending.send_pending(record)['skipped'], 'opening')
            with self.assertRaises(openings.OpeningNotAnEInvoice):
                zatca_sending.send_now(waiting[status].name)
        self.assertEqual(zatca_sending._due_invoices(self.company, 'Sales Invoice', 10), [])
        zatca_sending.alert_near_reporting_limit()
        self.assertEqual(self.calls, [])
        self.assertEqual([frappe.get_doc(SIAF, name).as_dict() for name in records.values()], before)

        self.assertEqual({row['record'] for row in openings.held_records(self.company)}, set(records.values()))
        status = zatca_sending.get_sending_status(company=self.company)
        self.assertEqual(len(status['data']), 2)
        self.assertEqual(status['near_deadline'], 0)
        for row in status['data']:
            self.assertTrue(row['held'])
            self.assertIn(row['invoice'], row['held_message'])
            self.assertFalse(row['can_send'])
            self.assertIsNone(row['hours_left'])

        # A note on one that waits is an opening's note, and a renewal of the certificate does not wait for them.
        note = self.note_on(waiting['Resend']).insert(ignore_permissions=True)
        with self.assertRaises(openings.OpeningNotAnEInvoice):
            note.submit()
        settings_module.revoke_business_settings(settings.name, self.company)
        self.assertEqual(frappe.db.get_value(SETTINGS, settings.name, 'status'), 'Revoked')

    def test_held_records_finds_a_waiting_note_by_the_opening_under_it(self):
        opening, sale = self.submitted_opening(), self.sell([('food', 2, 32)])
        unmarked = self.note_on(opening, is_opening='No').insert(ignore_permissions=True)
        listed = self.give_back(sale, REASON)
        listed.append('custom_return_against_additional_references', {'sales_invoice': opening.name})
        listed.save(ignore_permissions=True)
        for note in (unmarked, listed):
            with mock.patch.object(openings, 'refuse_tax_rows'):
                note.submit()
            self.record_of(note.name, 'Ready For Batch', 0)
        self.record_of(sale.name, 'Ready For Batch', 0)
        held = {row['invoice'] for row in openings.held_records(self.company)}
        self.assertEqual(held, {unmarked.name, listed.name})

    def test_the_openings_zatca_holds_are_counted_for_the_vat_papers(self):
        def count(**period):
            found = openings.accepted_by_zatca(self.company, **period)
            return found['documents'], flt(found['vat'], 2)

        opening, waiting, sale = self.submitted_before_the_lock(), self.submitted_before_the_lock(), self.sell([('food', 1, 32)])
        self.submitted_opening()
        self.record_of(waiting.name, 'Ready For Batch', 0)
        self.record_of(sale.name, 'Accepted', 1)
        self.name_the_opening(sale, opening)
        self.assertEqual(count(), (0, 0))
        self.record_of(opening.name, 'Accepted', 1)
        self.assertEqual(count(), (1, 75))
        note = self.note_on(opening, is_opening='No').insert(ignore_permissions=True)
        note.submit()
        self.record_of(note.name, 'Accepted with warnings', 1)
        self.assertEqual(count(), (2, 0), 'the note takes its VAT back')
        day = opening.posting_date
        self.assertEqual(count(from_date=day, to_date=day), (2, 0))
        self.assertEqual(count(from_date=add_days(day, 1)), (0, 0))
        self.assertEqual(count(to_date=add_days(day, -1)), (0, 0))
        # The papers read no POS Invoice: its consolidated Sales Invoice, without the mark, is already in their totals.
        till = frappe.new_doc('POS Invoice')
        till.update({'name': 'ZO-POS-OPENING', 'company': self.company, 'is_opening': 'Yes', 'docstatus': 1,
                     'posting_date': day, 'base_total_taxes_and_charges': 30})
        till.db_insert()
        record = self.record_of(till.name, 'Accepted', 1)
        frappe.db.set_value(SIAF, record, 'invoice_doctype', 'POS Invoice')
        self.assertEqual(count(), (2, 0))

    def test_the_sending_list_counts_a_held_record_apart_from_the_waiting_ones(self):
        opening, sale = self.submitted_before_the_lock(), self.sell([('food', 1, 32)])
        for doc in (opening, sale):
            self.record_of(doc.name, 'Ready For Batch', 0)
        self.phase_2()
        status = zatca_sending.get_sending_status(company=self.company)
        self.assertEqual(status['counts'], {'sent': 0, 'not_sent': 1, 'failed': 0})
        self.assertEqual((status['held'], status['total']), (1, 2))
        groups = {row['invoice']: row['status_group'] for row in status['data']}
        self.assertEqual(groups, {opening.name: 'held', sale.name: 'not_sent'})
        for group, doc in (('held', opening), ('not_sent', sale)):
            status = zatca_sending.get_sending_status(company=self.company, status_group=group)
            self.assertEqual(([row['invoice'] for row in status['data']], status['total']), ([doc.name], 1))

    def test_the_sending_list_leaves_out_an_opening_with_no_record(self):
        plain, reported = self.submitted_opening(), self.submitted_before_the_lock()
        self.record_of(reported.name, 'Accepted', 1)
        sale = self.sell([('food', 1, 32)])
        self.name_the_opening(sale, plain)
        # A note goes by the opening under it, with the mark or without: ZATCA has to hear of one on `reported`.
        kept, due = self.note_on(plain, is_opening='No'), self.note_on(reported)
        for note in (kept, due):
            note.insert(ignore_permissions=True).submit()
        self.phase_2()
        listed = {row['invoice'] for row in zatca_sending.get_sending_status(company=self.company)['data']}
        self.assertEqual(listed, {reported.name, sale.name, due.name})
        names = [doc.name for doc in (plain, reported, sale, kept, due)]
        self.assertEqual(openings.never_sent('Sales Invoice', names), {plain.name, reported.name, kept.name})
        self.assertEqual(openings.never_sent('Sales Invoice', []), set())
