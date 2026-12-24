"""ZATCA sending on a site: standard invoices go live under batches, the scheduled modes, «send now» (permissions,
final statuses, no double send), the status list's filters and the 24 hour alert. ZATCA itself is never called:
`submit_to_zatca` is mocked, and so is the commit the send path makes, so every test rolls back.

Outside the doctype folders and on ZeroneSiteTestCase on purpose: a FrappeTestCase or IntegrationTestCase makes
the runner preload ERPNext's test masters, which assume a USD site and fail on a SAR one. The base takes a savepoint
per test and rolls back to it once the commit/rollback mocks below are stopped."""

import contextlib
import datetime
import unittest
from unittest import mock

import frappe
from frappe.utils import now_datetime
from result import Err, Ok

from ksa_compliance import zatca_sending
from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields import (
    SalesInvoiceAdditionalFields,
)
from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields import (
    sales_invoice_additional_fields as siaf_module,
)
from ksa_compliance.invoice import InvoiceMode
from ksa_compliance.zatca_api import ReportOrClearInvoiceError, ReportOrClearInvoiceResult
from ksa_compliance.standard_doctypes import sales_invoice as si_hooks
from ksa_compliance.standard_doctypes.payment_entry import payment_entry as pe_hooks
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

SIAF = 'Sales Invoice Additional Fields'
COMPANY = '_ZS Company'
CUSTOMER = '_ZS Customer'


def _invoice(name, posted_at: datetime.datetime, customer=CUSTOMER, company=COMPANY):
    doc = frappe.new_doc('Sales Invoice')
    doc.name, doc.company, doc.customer, doc.customer_name = name, company, customer, customer
    doc.posting_date, doc.posting_time = posted_at.date(), posted_at.time()
    doc.docstatus, doc.grand_total, doc.currency = 1, 115, 'SAR'
    doc.db_insert()


def _taxes(invoice, *rows):
    """The invoice's taxes table: (description, account, amount, rate), and ERPNext's one total of it."""
    for idx, (description, account, amount, rate) in enumerate(rows, 1):
        doc = frappe.new_doc('Sales Taxes and Charges')
        doc.name, doc.parent, doc.parenttype, doc.parentfield = f'{invoice}-TAX-{idx}', invoice, 'Sales Invoice', 'taxes'
        doc.idx, doc.description, doc.account_head, doc.rate = idx, description, account, rate
        doc.charge_type = 'On Net Total' if rate else 'Actual'
        doc.tax_amount = doc.tax_amount_after_discount_amount = amount
        doc.base_tax_amount = doc.base_tax_amount_after_discount_amount = amount
        doc.db_insert()
    frappe.db.set_value('Sales Invoice', invoice, 'total_taxes_and_charges', sum(row[2] for row in rows))


def _account(name, account_type, root_type):
    doc = frappe.new_doc('Account')
    doc.name, doc.account_name, doc.company = name, name, COMPANY
    doc.account_type, doc.root_type = account_type, root_type
    doc.db_insert()


def _prepayment(name, posted_at: datetime.datetime, customer=CUSTOMER, company=COMPANY, prepayment=1):
    doc = frappe.new_doc('Payment Entry')
    doc.name, doc.company, doc.payment_type, doc.party_type = name, company, 'Receive', 'Customer'
    doc.party, doc.party_name, doc.posting_date = customer, customer, posted_at.date()
    doc.docstatus, doc.paid_amount, doc.received_amount, doc.paid_from_account_currency = 1, 115, 115, 'SAR'
    doc.custom_prepayment_invoice = prepayment
    doc.db_insert()


def _siaf(name, invoice, status, docstatus=0, transaction='0200000', latest=1, doctype='Sales Invoice', created=None):
    doc = frappe.new_doc(SIAF)
    if created:
        doc.creation = doc.modified = created
    doc.name, doc.sales_invoice, doc.invoice_doctype = name, invoice, doctype
    doc.integration_status, doc.docstatus, doc.is_latest, doc.invoice_type_transaction = (
        status,
        docstatus,
        latest,
        transaction,
    )
    doc.db_insert()


def _business_settings(name, company, status='Active', enabled=1, mode='Batches', paused=0):
    doc = frappe.new_doc('ZATCA Business Settings')
    doc.name, doc.company, doc.status, doc.enable_zatca_integration, doc.sync_with_zatca = (
        name,
        company,
        status,
        enabled,
        mode,
    )
    doc.sending_paused = paused
    doc.db_insert()


def _user(email, roles=('Accounts Manager',), enabled=1, user_type='System User'):
    doc = frappe.new_doc('User')
    doc.name = doc.email = email
    doc.first_name, doc.enabled, doc.user_type = email.split('@')[0], enabled, user_type
    doc.db_insert()
    for i, role in enumerate(roles, 1):
        has_role = frappe.new_doc('Has Role')
        has_role.name = f'{email}-{role}'
        has_role.parent, has_role.parenttype, has_role.parentfield, has_role.idx, has_role.role = (
            email,
            'User',
            'roles',
            i,
            role,
        )
        has_role.db_insert()


def _company_permission(user, company, applicable_for):
    doc = frappe.new_doc('User Permission')
    doc.name = f'{user}-{company}-{applicable_for}'
    doc.user, doc.allow, doc.for_value, doc.applicable_for = user, 'Company', company, applicable_for
    doc.apply_to_all_doctypes, doc.hide_descendants = 0 if applicable_for else 1, 1
    doc.db_insert()
    frappe.cache.hdel('user_permissions', user)


class _SendingTestCase(ZeroneSiteTestCase):
    mock_companies = True

    def setUp(self):
        super().setUp()
        # The send path commits its outcome; in tests that would defeat the rollback. These patches are stopped
        # before the base's rollback cleanup runs (cleanups run last-in, first-out), so the real rollback happens.
        for target in ('commit', 'rollback'):
            patcher = mock.patch.object(frappe.db, target)
            patcher.start()
            self.addCleanup(patcher.stop)
        if self.mock_companies:
            companies = mock.patch.object(zatca_sending, '_readable_zatca_companies', return_value=[COMPANY])
            companies.start()
            self.addCleanup(companies.stop)
        # The back-off of a refused certificate lives in Redis, which no rollback undoes: none before, none after
        frappe.cache.delete_keys(zatca_sending._backoff_key(''))
        self.addCleanup(frappe.cache.delete_keys, zatca_sending._backoff_key(''))

    def tearDown(self):
        frappe.local.message_log = []
        super().tearDown()


class TestStandardIsAlwaysLive(_SendingTestCase):
    def _submit(self, sync_with_zatca, transaction):
        invoice = frappe._dict(doctype='Sales Invoice', name='_ZS-SUBMIT', company=COMPANY, is_consolidated=0)
        settings = frappe._dict(enable_zatca_integration=1, sync_with_zatca=sync_with_zatca)
        siaf = mock.MagicMock(invoice_type_transaction=transaction)
        siaf.name = '_ZS-SIAF-SUBMIT'
        with (
            mock.patch.object(si_hooks, '_should_enable_zatca_for_invoice', return_value=True),
            mock.patch.object(si_hooks.ZATCABusinessSettings, 'for_invoice', return_value=settings),
            mock.patch.object(si_hooks.SalesInvoiceAdditionalFields, 'create_for_invoice', return_value=siaf),
            mock.patch.object(si_hooks.ZATCAPrecomputedInvoice, 'for_invoice', return_value=None),
            mock.patch.object(si_hooks.frappe.utils.background_jobs, 'enqueue') as enqueue,
        ):
            si_hooks.create_sales_invoice_additional_fields_doctype(invoice, 'on_submit')
        siaf.insert.assert_called_once()
        return enqueue

    def test_a_standard_invoice_is_cleared_at_once_under_batches(self):
        enqueue = self._submit('Batches', '0100000')
        enqueue.assert_called_once_with(
            'ksa_compliance.zatca_sending.send_pending_job', siaf_name='_ZS-SIAF-SUBMIT', enqueue_after_commit=True
        )

    def test_a_standard_invoice_is_cleared_at_once_under_the_scheduled_modes(self):
        for mode in ('At a set time', 'Every 24 hours'):
            self.assertTrue(self._submit(mode, '0100000').called, mode)

    def test_a_simplified_invoice_waits_unless_live(self):
        self.assertFalse(self._submit('Batches', '0200000').called)
        self.assertFalse(self._submit('At a set time', '0200000').called)
        self.assertFalse(self._submit('Every 24 hours', '0200000').called)
        self.assertTrue(self._submit('Live', '0200000').called)


class TestModeSelection(_SendingTestCase):
    def _resolver(self, mode, company=COMPANY, near=False):
        resolver = mock.MagicMock()
        resolver.mode.return_value = mode
        resolver.company.return_value = company
        resolver.near_reporting_limit.return_value = near
        resolver.paused.return_value = False
        return resolver

    def test_the_hourly_run_per_mode(self):
        new_simplified = frappe._dict(integration_status='Ready For Batch', invoice_type_transaction='0200000')
        for mode, expected in (('Live', True), ('Batches', True), ('At a set time', False), ('Every 24 hours', False)):
            self.assertEqual(
                zatca_sending.should_send_in_run(new_simplified, self._resolver(mode), None), expected, mode
            )
        # near the reporting limit it goes anyway
        self.assertTrue(
            zatca_sending.should_send_in_run(new_simplified, self._resolver('Every 24 hours', near=True), None)
        )

    def test_a_scheduled_run_sends_only_its_companies(self):
        row = frappe._dict(integration_status='Ready For Batch', invoice_type_transaction='0200000')
        self.assertTrue(zatca_sending.should_send_in_run(row, self._resolver('At a set time'), [COMPANY]))
        self.assertFalse(zatca_sending.should_send_in_run(row, self._resolver('At a set time', 'Other'), [COMPANY]))
        device_row = frappe._dict(row, precomputed_invoice='_ZS-PRE')
        self.assertFalse(zatca_sending.should_send_in_run(device_row, self._resolver('At a set time'), [COMPANY]))

    @staticmethod
    def _time_of_day(moment):
        return datetime.timedelta(hours=moment.hour, minutes=moment.minute, seconds=moment.second)

    def test_the_dispatcher_starts_one_job_per_due_company(self):
        now = now_datetime()
        settings = [
            frappe._dict(
                name='_ZS-S1',
                company='A',
                sync_with_zatca='Every 24 hours',
                sync_time=None,
                last_scheduled_sync=now - datetime.timedelta(hours=25),
            ),
            frappe._dict(
                name='_ZS-S2',
                company='B',
                sync_with_zatca='Every 24 hours',
                sync_time=None,
                last_scheduled_sync=now - datetime.timedelta(hours=1),
            ),
            frappe._dict(
                name='_ZS-S3',
                company='C',
                sync_with_zatca='At a set time',
                sync_time=self._time_of_day(now - datetime.timedelta(minutes=10)),  # never ran; the time just passed
                last_scheduled_sync=None,
            ),
            frappe._dict(
                name='_ZS-S4',
                company='D',
                sync_with_zatca='At a set time',
                sync_time=self._time_of_day(now + datetime.timedelta(hours=2)),  # never ran; the time is to come
                last_scheduled_sync=None,
            ),
        ]
        with (
            mock.patch.object(zatca_sending.frappe, 'get_all', return_value=settings),
            mock.patch.object(zatca_sending.frappe.db, 'set_value') as set_value,
            mock.patch.object(zatca_sending.frappe, 'enqueue') as enqueue,
        ):
            zatca_sending.dispatch_scheduled_sending()
        self.assertEqual([c.kwargs['companies'] for c in enqueue.call_args_list], [['A'], ['C']])
        self.assertTrue(all(c.kwargs['deduplicate'] for c in enqueue.call_args_list))
        self.assertEqual([c.args[1] for c in set_value.call_args_list], ['_ZS-S1', '_ZS-S3'])

    def test_a_run_that_is_not_queued_stays_due_and_is_logged(self):
        # enqueue answers None when the deduplicated job of the previous run is still queued or running
        now = now_datetime()
        settings = [
            frappe._dict(
                name='_ZS-S1',
                company='A',
                sync_with_zatca='Every 24 hours',
                sync_time=None,
                last_scheduled_sync=now - datetime.timedelta(hours=25),
            )
        ]
        with (
            mock.patch.object(zatca_sending.frappe, 'get_all', return_value=settings),
            mock.patch.object(zatca_sending.frappe.db, 'set_value') as set_value,
            mock.patch.object(zatca_sending.frappe, 'enqueue', return_value=None) as enqueue,
            mock.patch.object(zatca_sending.logger, 'warning') as warning,
        ):
            zatca_sending.dispatch_scheduled_sending()
        enqueue.assert_called_once()
        set_value.assert_not_called()  # still due: the next check queues it once the previous run ends
        self.assertIn('_ZS-S1', warning.call_args.args[0])


class TestSendNow(_SendingTestCase):
    def setUp(self):
        super().setUp()
        _invoice('_ZS-INV-1', now_datetime())
        _siaf('_ZS-SIAF-1', '_ZS-INV-1', 'Ready For Batch')

    def _accept(self, doc):
        doc.integration_status = 'Accepted'
        frappe.db.set_value(SIAF, doc.name, {'integration_status': 'Accepted', 'docstatus': 1})
        return Ok('Invoice sent to ZATCA. Integration status: Accepted')

    def test_sends_and_returns_the_new_status(self):
        with mock.patch.object(
            SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=self._accept
        ) as submit:
            result = zatca_sending.send_now('_ZS-INV-1')
        submit.assert_called_once()
        self.assertEqual(result['integration_status'], 'Accepted')
        self.assertEqual(result['status_group'], 'sent')
        self.assertTrue(result['sent'])

    def test_a_second_send_is_refused_once_final(self):
        with mock.patch.object(
            SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=self._accept
        ) as submit:
            zatca_sending.send_now('_ZS-INV-1')
            with self.assertRaises(frappe.ValidationError):
                zatca_sending.send_now('_ZS-INV-1')
        submit.assert_called_once()

    def test_refuses_final_statuses(self):
        for status in ('Accepted', 'Accepted with warnings', 'Rejected', 'Duplicate', 'Clearance switched off'):
            frappe.db.set_value(SIAF, '_ZS-SIAF-1', {'integration_status': status, 'docstatus': 1})
            with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit:
                with self.assertRaises(frappe.ValidationError, msg=status):
                    zatca_sending.send_now('_ZS-INV-1')
            submit.assert_not_called()

    def test_no_double_send_while_one_is_running(self):
        with zatca_sending._send_lock('_ZS-SIAF-1') as held:
            self.assertTrue(held)
            with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit:
                with self.assertRaises(zatca_sending.ZatcaSendInProgress):
                    zatca_sending.send_now('_ZS-INV-1')
                self.assertEqual(zatca_sending.send_pending('_ZS-SIAF-1')['skipped'], 'in_progress')
            submit.assert_not_called()
        # released afterwards
        with zatca_sending._send_lock('_ZS-SIAF-1') as held:
            self.assertTrue(held)

    def test_requires_read_and_submit_permission(self):
        # without read it is «not found», as an unknown invoice is; without submit it is a permission error
        for denied, error in (('read', frappe.DoesNotExistError), ('submit', frappe.PermissionError)):

            def has_permission(doctype, ptype='read', doc=None, throw=False, **kwargs):
                if ptype == denied:
                    if throw:
                        raise frappe.PermissionError
                    return False
                return True

            with (
                mock.patch.object(zatca_sending.frappe, 'has_permission', side_effect=has_permission),
                mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit,
            ):
                with self.assertRaises(error, msg=denied):
                    zatca_sending.send_now('_ZS-INV-1')
            submit.assert_not_called()

    def test_a_user_without_invoice_permissions_is_refused(self):
        frappe.set_user('Guest')
        try:
            with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit:
                with self.assertRaises(frappe.DoesNotExistError):
                    zatca_sending.send_now('_ZS-INV-1')
            submit.assert_not_called()
        finally:
            frappe.set_user('Administrator')

    def test_an_unknown_and_an_unreadable_invoice_get_the_same_answer(self):
        def answer(invoice):
            frappe.local.message_log = []
            with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit:
                with self.assertRaises(frappe.ValidationError) as caught:
                    zatca_sending.send_now(invoice)
            submit.assert_not_called()
            return type(caught.exception), str(caught.exception).replace(invoice, '<invoice>'), frappe.local.message_log

        frappe.set_user('Guest')
        try:
            unreadable = answer('_ZS-INV-1')
            unknown = answer('_ZS-INV-NONE')
        finally:
            frappe.set_user('Administrator')
        self.assertEqual(unreadable, unknown)
        self.assertIs(unknown[0], frappe.DoesNotExistError)

    def test_the_status_is_checked_again_inside_the_lock(self):
        """Another worker sends the invoice while this one waits for the lock: nothing is sent twice."""
        real_lock = zatca_sending._send_lock

        @contextlib.contextmanager
        def lock_taken_after_another_send(siaf_name):
            with real_lock(siaf_name) as held:
                frappe.db.set_value(SIAF, siaf_name, {'integration_status': 'Accepted', 'docstatus': 1})
                yield held

        with (
            mock.patch.object(zatca_sending, '_send_lock', lock_taken_after_another_send),
            mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit,
        ):
            with self.assertRaises(frappe.ValidationError) as caught:
                zatca_sending.send_now('_ZS-INV-1')
            self.assertIs(type(caught.exception), frappe.ValidationError)  # final, not «in progress»
            frappe.db.set_value(SIAF, '_ZS-SIAF-1', {'integration_status': 'Ready For Batch', 'docstatus': 0})
            result = zatca_sending.send_pending('_ZS-SIAF-1')
        submit.assert_not_called()
        self.assertEqual((result['skipped'], result['sent'], result['outcome']), ('not_pending', False, None))
        self.assertEqual(result['integration_status'], 'Accepted')

    def test_the_answer_is_in_the_users_language(self):
        with (
            mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=self._accept),
            mock.patch.object(zatca_sending, '_', side_effect=lambda text: f'«{text}»'),
        ):
            result = zatca_sending.send_now('_ZS-INV-1')
        self.assertEqual(result['message'], '«Invoice sent to ZATCA. Integration status: {0}»'.format('«Accepted»'))

    def _reply(self, status, docstatus):
        """A submit_to_zatca that stores what ZATCA answered and returns Ok, as the real one does for every reply."""

        def submit(doc):
            doc.integration_status = status
            frappe.db.set_value(SIAF, doc.name, {'integration_status': status, 'docstatus': docstatus})
            return Ok(f'Invoice sent to ZATCA. Integration status: {status}')

        return submit

    def test_the_answer_follows_the_stored_status(self):
        cases = (
            ('Accepted', 1, True, 'sent', 'sent'),
            ('Accepted with warnings', 1, True, 'sent', 'sent'),
            ('Rejected', 1, False, 'failed', 'failed'),
            ('Duplicate', 1, True, 'sent', 'sent'),
            ('Resend', 0, False, 'retrying', 'not_sent'),
        )
        for status, docstatus, sent, outcome, group in cases:
            frappe.db.set_value(SIAF, '_ZS-SIAF-1', {'integration_status': 'Ready For Batch', 'docstatus': 0})
            with mock.patch.object(
                SalesInvoiceAdditionalFields,
                'submit_to_zatca',
                autospec=True,
                side_effect=self._reply(status, docstatus),
            ):
                result = zatca_sending.send_now('_ZS-INV-1')
            self.assertEqual(
                (result['sent'], result['outcome'], result['status_group'], result['integration_status']),
                (sent, outcome, group, status),
                status,
            )
            self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-1', 'integration_status'), status)

    def test_a_superseded_draft_is_never_sent(self):
        # fix_rejection (or anything else) made a newer document for the invoice; the old draft stays pending
        _siaf('_ZS-SIAF-OLD', '_ZS-INV-1', 'Resend', latest=0)
        with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit:
            result = zatca_sending.send_pending('_ZS-SIAF-OLD')
        submit.assert_not_called()
        self.assertEqual(result['skipped'], 'not_pending')

    def test_the_runs_skip_a_superseded_draft(self):
        from ksa_compliance.background_jobs import build_query

        _siaf('_ZS-SIAF-OLD', '_ZS-INV-1', 'Resend', latest=0)
        names = [row.name for row in build_query(None, 1000).run(as_dict=True)]
        self.assertIn('_ZS-SIAF-1', names)
        self.assertNotIn('_ZS-SIAF-OLD', names)

    def test_fix_rejection_takes_only_a_submitted_rejected_document(self):
        settings = frappe._dict(sync_with_zatca='Batches')
        new_doc = mock.MagicMock(invoice_type_transaction='0200000')
        new_doc.name = '_ZS-SIAF-NEW'
        with (
            mock.patch.object(siaf_module.ZATCABusinessSettings, 'for_invoice', return_value=settings),
            mock.patch.object(SalesInvoiceAdditionalFields, 'create_for_invoice', return_value=new_doc) as create,
        ):
            for status, docstatus in (('Ready For Batch', 0), ('Resend', 0), ('Accepted', 1), ('Duplicate', 1)):
                frappe.db.set_value(SIAF, '_ZS-SIAF-1', {'integration_status': status, 'docstatus': docstatus})
                with self.assertRaises(frappe.ValidationError, msg=status):
                    siaf_module.fix_rejection('_ZS-SIAF-1')
            create.assert_not_called()
            frappe.db.set_value(SIAF, '_ZS-SIAF-1', {'integration_status': 'Rejected', 'docstatus': 1})
            siaf_module.fix_rejection('_ZS-SIAF-1')
        create.assert_called_once()

    def test_a_duplicate_says_zatca_already_has_it(self):
        with mock.patch.object(
            SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=self._reply('Duplicate', 1)
        ):
            result = zatca_sending.send_now('_ZS-INV-1')
        self.assertEqual((result['sent'], result['outcome'], result['status_group']), (True, 'sent', 'sent'))
        self.assertEqual(result['integration_status'], 'Duplicate')  # still visible as Duplicate
        self.assertEqual(result['message'], 'ZATCA already has this invoice (Duplicate); there is nothing more to send')
        counts = zatca_sending.get_sending_status()['counts']
        self.assertEqual((counts['sent'], counts['failed']), (1, 0))

    def test_a_send_zatca_did_not_answer_is_not_called_sent(self):
        # Sandbox run 4 Dec: with ZATCA unreachable the submit path stores Resend and returns Ok, and the answer said
        # «Invoice sent to ZATCA. Integration status: Resend». Nothing reached ZATCA: say it will be tried again.
        with mock.patch.object(
            SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=self._reply('Resend', 0)
        ):
            result = zatca_sending.send_now('_ZS-INV-1')
        self.assertEqual((result['sent'], result['outcome']), (False, 'retrying'))
        self.assertEqual(result['message'], 'Sending failed; it will be tried again')

    def test_an_exception_leaves_it_pending_and_says_so(self):
        with mock.patch.object(
            SalesInvoiceAdditionalFields, 'submit_to_zatca', side_effect=RuntimeError('token=abc123 connection reset')
        ):
            result = zatca_sending.send_now('_ZS-INV-1')
        self.assertEqual((result['sent'], result['outcome'], result['status_group']), (False, 'retrying', 'not_sent'))
        self.assertNotIn('abc123', str(result))  # the exception text stays in the log
        self.assertEqual(
            frappe.db.get_value(SIAF, '_ZS-SIAF-1', ['integration_status', 'docstatus']), ('Ready For Batch', 0)
        )

    def test_the_document_is_read_for_update_inside_the_lock(self):
        real_get_doc = frappe.get_doc
        with (
            mock.patch.object(zatca_sending.frappe, 'get_doc', side_effect=real_get_doc) as get_doc,
            mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=self._accept),
        ):
            zatca_sending.send_now('_ZS-INV-1')
        get_doc.assert_any_call(SIAF, '_ZS-SIAF-1', for_update=True)

    def test_bulk_queues_one_job_per_company_and_returns_at_once(self):
        _invoice('_ZS-INV-2', now_datetime())
        _siaf('_ZS-SIAF-2', '_ZS-INV-2', 'Ready For Batch')
        _invoice('_ZS-INV-B', now_datetime(), company='_ZS Company B')
        _siaf('_ZS-SIAF-B', '_ZS-INV-B', 'Ready For Batch')
        with (
            mock.patch('frappe.utils.background_jobs.enqueue', return_value=mock.MagicMock()) as enqueue,
            mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit,
        ):
            queued = zatca_sending.send_now_bulk(frappe.as_json(['_ZS-INV-1', '_ZS-INV-B', '_ZS-INV-2', '_ZS-NONE']))
        submit.assert_not_called()  # nothing is sent inside the request
        calls = {c.kwargs['company']: c.kwargs for c in enqueue.call_args_list}
        self.assertEqual(len(enqueue.call_args_list), 2)
        self.assertEqual(calls[COMPANY]['invoices'], ['_ZS-INV-1', '_ZS-INV-2'])
        self.assertEqual(calls['_ZS Company B']['invoices'], ['_ZS-INV-B'])
        self.assertTrue(all(c['deduplicate'] for c in calls.values()))
        self.assertNotEqual(calls[COMPANY]['job_id'], calls['_ZS Company B']['job_id'])
        self.assertEqual([r['invoice'] for r in queued['refused']], ['_ZS-NONE'])

        # The job of one company runs; the other company's job is gone without running
        with mock.patch.object(
            SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=self._accept
        ):
            zatca_sending.send_now_bulk_job(queued['bulk_id'], COMPANY, ['_ZS-INV-1', '_ZS-INV-2'], 'Sales Invoice')
        with mock.patch.object(zatca_sending, '_bulk_job_alive', return_value=True):
            running = zatca_sending.get_bulk_send_status(queued['bulk_id'])
        self.assertEqual((running['done'], running['pending'], running['sent']), (False, 1, 2))
        with mock.patch.object(zatca_sending, '_bulk_job_alive', return_value=False):
            status = zatca_sending.get_bulk_send_status(queued['bulk_id'])
        self.assertTrue(status['done'])
        self.assertEqual((status['sent'], status['failed'], status['retrying']), (2, 2, 0))

        # Another user cannot read it
        frappe.set_user('Guest')
        try:
            with self.assertRaises(frappe.DoesNotExistError):
                zatca_sending.get_bulk_send_status(queued['bulk_id'])
        finally:
            frappe.set_user('Administrator')

    def test_bulk_counts_an_invoice_another_sender_holds_as_retrying(self):
        with mock.patch('frappe.utils.background_jobs.enqueue', return_value=mock.MagicMock()):
            queued = zatca_sending.send_now_bulk(['_ZS-INV-1'])
        with zatca_sending._send_lock('_ZS-SIAF-1'):
            zatca_sending.send_now_bulk_job(queued['bulk_id'], COMPANY, ['_ZS-INV-1'], 'Sales Invoice')
        status = zatca_sending.get_bulk_send_status(queued['bulk_id'])
        self.assertEqual((status['done'], status['sent'], status['failed'], status['retrying']), (True, 0, 0, 1))

    def test_bulk_refuses_a_company_whose_bulk_send_is_running(self):
        with mock.patch('frappe.utils.background_jobs.enqueue', return_value=None):  # deduplicated: still running
            queued = zatca_sending.send_now_bulk(['_ZS-INV-1'])
        self.assertEqual(queued['jobs'], [])
        self.assertEqual([r['invoice'] for r in queued['refused']], ['_ZS-INV-1'])

    def test_bulk_is_capped(self):
        with self.assertRaises(frappe.ValidationError):
            zatca_sending.send_now_bulk([f'_ZS-{i}' for i in range(zatca_sending.BULK_LIMIT + 1)])


class TestPrepayments(_SendingTestCase):
    def _submit(self, sync_with_zatca, transaction):
        entry = frappe._dict(
            doctype='Payment Entry', name='_ZS-PE-SUBMIT', company=COMPANY, custom_prepayment_invoice=1
        )
        settings = frappe._dict(enable_zatca_integration=1, sync_with_zatca=sync_with_zatca)
        siaf = mock.MagicMock(invoice_type_transaction=transaction)
        siaf.name = '_ZS-SIAF-PE-SUBMIT'
        with (
            mock.patch.object(pe_hooks.ZATCABusinessSettings, 'for_invoice', return_value=settings),
            mock.patch.object(pe_hooks.SalesInvoiceAdditionalFields, 'create_for_invoice', return_value=siaf),
            mock.patch.object(pe_hooks.frappe.utils.background_jobs, 'enqueue') as enqueue,
        ):
            pe_hooks.create_prepayment_invoice_additional_fields_doctype(entry, 'on_submit')
        siaf.insert.assert_called_once()
        return enqueue

    def test_a_prepayment_goes_through_the_locked_path(self):
        enqueue = self._submit('Batches', '0100000')  # standard: cleared at once whatever the mode
        enqueue.assert_called_once_with(
            'ksa_compliance.zatca_sending.send_pending_job', siaf_name='_ZS-SIAF-PE-SUBMIT', enqueue_after_commit=True
        )
        self.assertFalse(self._submit('Every 24 hours', '0200000').called)
        self.assertTrue(self._submit('Live', '0200000').called)

    def test_the_prepayment_send_takes_the_lock(self):
        _prepayment('_ZS-PE-1', now_datetime())
        _siaf('_ZS-SIAF-PE-1', '_ZS-PE-1', 'Ready For Batch', doctype='Payment Entry')
        with zatca_sending._send_lock('_ZS-SIAF-PE-1') as held:
            self.assertTrue(held)
            with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit:
                zatca_sending.send_pending_job('_ZS-SIAF-PE-1')
                # a job enqueued before the upgrade, by the old function
                pe_hooks._submit_additional_fields(frappe.get_doc(SIAF, '_ZS-SIAF-PE-1'))
                siaf_module._submit_additional_fields(frappe.get_doc(SIAF, '_ZS-SIAF-PE-1'))
                with self.assertRaises(zatca_sending.ZatcaSendInProgress):
                    zatca_sending.send_now('_ZS-PE-1', 'Payment Entry')
            submit.assert_not_called()

    def test_prepayments_are_listed_and_sent_now(self):
        _prepayment('_ZS-PE-2', now_datetime() - datetime.timedelta(days=1))
        _siaf('_ZS-SIAF-PE-2', '_ZS-PE-2', 'Ready For Batch', doctype='Payment Entry')
        _prepayment('_ZS-PE-PLAIN', now_datetime(), prepayment=0)  # an ordinary payment: not an invoice
        result = zatca_sending.get_sending_status(invoice_doctype='Payment Entry', company=COMPANY)
        names = [r['invoice'] for r in result['data'] if r['invoice'].startswith('_ZS-')]
        self.assertEqual(names, ['_ZS-PE-2'])
        row = result['data'][[r['invoice'] for r in result['data']].index('_ZS-PE-2')]
        self.assertEqual((row['customer'], row['status_group'], row['can_send']), (CUSTOMER, 'not_sent', True))
        self.assertTrue(row['near_deadline'])  # issued at midnight a day ago

        def accept(doc):
            frappe.db.set_value(SIAF, doc.name, {'integration_status': 'Accepted', 'docstatus': 1})
            return Ok('Accepted')

        with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=accept):
            sent = zatca_sending.send_now('_ZS-PE-2', 'Payment Entry')
        self.assertEqual((sent['sent'], sent['outcome']), (True, 'sent'))

    def test_prepayment_send_now_checks_permissions(self):
        _prepayment('_ZS-PE-3', now_datetime())
        _siaf('_ZS-SIAF-PE-3', '_ZS-PE-3', 'Ready For Batch', doctype='Payment Entry')
        frappe.set_user('Guest')
        try:
            with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit:
                with self.assertRaises(frappe.DoesNotExistError):  # unreadable: answered as not found
                    zatca_sending.send_now('_ZS-PE-3', 'Payment Entry')
            submit.assert_not_called()
        finally:
            frappe.set_user('Administrator')


class TestPrecomputedType(_SendingTestCase):
    def _precomputed(self, xml):
        _invoice('_ZS-PRE-INV', now_datetime())
        doc = frappe.new_doc(SIAF)
        doc.sales_invoice, doc.invoice_doctype, doc.precomputed, doc.invoice_xml = (
            '_ZS-PRE-INV',
            'Sales Invoice',
            1,
            xml,
        )
        doc.before_insert()
        return doc

    def test_the_type_comes_from_the_device_xml(self):
        doc = self._precomputed('<Invoice><cbc:InvoiceTypeCode name="0100000">388</cbc:InvoiceTypeCode></Invoice>')
        self.assertEqual(doc.invoice_type_transaction, '0100000')

    def test_without_one_in_the_xml_the_settings_decide(self):
        settings = frappe._dict(invoice_mode=InvoiceMode.Standard)
        with (
            mock.patch.object(siaf_module.ZATCABusinessSettings, 'for_invoice', return_value=settings),
            mock.patch.object(SalesInvoiceAdditionalFields, '_get_buyer_doc', return_value=None),
            mock.patch.object(siaf_module, '_check_invoice_for_export', return_value=False),
        ):
            doc = self._precomputed('<Invoice/>')
        self.assertEqual(doc.invoice_type_transaction, '0100000')


class TestPrecomputedBackfill(_SendingTestCase):
    def test_precomputed_rows_get_their_type_from_the_xml(self):
        from ksa_compliance.patches import _2026_11_28_backfill_precomputed_invoice_type as patch

        _invoice('_ZS-PRE-OLD', now_datetime())
        _siaf('_ZS-SIAF-PRE-OLD', '_ZS-PRE-OLD', 'Ready For Batch', transaction='')
        _invoice('_ZS-PRE-DONE', now_datetime())
        _siaf('_ZS-SIAF-PRE-DONE', '_ZS-PRE-DONE', 'Accepted', docstatus=1, transaction='')
        xml = '<Invoice><cbc:InvoiceTypeCode name="0100000">388</cbc:InvoiceTypeCode></Invoice>'
        for name in ('_ZS-SIAF-PRE-OLD', '_ZS-SIAF-PRE-DONE'):
            frappe.db.set_value(SIAF, name, {'precomputed': 1, 'invoice_xml': xml}, update_modified=False)
        _invoice('_ZS-PRE-NOTYPE', now_datetime())
        _siaf('_ZS-SIAF-PRE-NOTYPE', '_ZS-PRE-NOTYPE', 'Accepted', docstatus=1, transaction='')
        frappe.db.set_value(SIAF, '_ZS-SIAF-PRE-NOTYPE', {'precomputed': 1, 'invoice_xml': '<Invoice/>'})
        _invoice('_ZS-PRE-TYPED', now_datetime())
        _siaf('_ZS-SIAF-PRE-TYPED', '_ZS-PRE-TYPED', 'Accepted', docstatus=1, transaction='0200000')
        frappe.db.set_value(SIAF, '_ZS-SIAF-PRE-TYPED', {'precomputed': 1, 'invoice_xml': xml})
        patch.execute()
        patch.execute()  # runs again harmlessly
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-PRE-OLD', 'invoice_type_transaction'), '0100000')
        # sent and failed rows too, for the report's type filter and column
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-PRE-DONE', 'invoice_type_transaction'), '0100000')
        self.assertFalse(frappe.db.get_value(SIAF, '_ZS-SIAF-PRE-NOTYPE', 'invoice_type_transaction'))
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-PRE-TYPED', 'invoice_type_transaction'), '0200000')


class TestStatusList(_SendingTestCase):
    def setUp(self):
        super().setUp()
        now = now_datetime()
        _invoice('_ZS-SENT', now - datetime.timedelta(hours=2))
        _siaf('_ZS-SIAF-SENT', '_ZS-SENT', 'Accepted', docstatus=1)
        _invoice('_ZS-PENDING', now - datetime.timedelta(hours=21))
        _siaf('_ZS-SIAF-PENDING', '_ZS-PENDING', 'Resend')
        _invoice('_ZS-FAILED', now - datetime.timedelta(hours=3), customer='_ZS Other')
        _siaf('_ZS-SIAF-FAILED', '_ZS-FAILED', 'Rejected', docstatus=1, transaction='0100000')
        _siaf('_ZS-SIAF-FAILED-OLD', '_ZS-FAILED', 'Ready For Batch', latest=0)  # an earlier generation
        _invoice('_ZS-NOSIAF', now - datetime.timedelta(days=1))

    def _names(self, **filters):
        return sorted(
            r['invoice'] for r in zatca_sending.get_sending_status(**filters)['data'] if r['invoice'].startswith('_ZS-')
        )

    def test_status_groups(self):
        self.assertEqual(self._names(status_group='sent'), ['_ZS-SENT'])
        self.assertEqual(self._names(status_group='not_sent'), ['_ZS-NOSIAF', '_ZS-PENDING'])
        self.assertEqual(self._names(status_group='failed'), ['_ZS-FAILED'])
        self.assertEqual(len(self._names()), 4)

    def test_counts_and_deadline(self):
        result = zatca_sending.get_sending_status(company=COMPANY)
        self.assertGreaterEqual(result['counts']['not_sent'], 2)
        self.assertGreaterEqual(result['near_deadline'], 1)
        pending = next(r for r in result['data'] if r['invoice'] == '_ZS-PENDING')
        self.assertTrue(pending['can_send'])
        self.assertTrue(pending['near_deadline'])
        self.assertEqual(pending['invoice_type'], 'Simplified')

    def test_type_customer_and_date_filters(self):
        self.assertEqual(self._names(invoice_type='Standard'), ['_ZS-FAILED'])
        self.assertEqual(self._names(invoice_type='Simplified'), ['_ZS-PENDING', '_ZS-SENT'])
        self.assertEqual(self._names(customer='_ZS Other'), ['_ZS-FAILED'])
        today = now_datetime().date()
        self.assertNotIn('_ZS-NOSIAF', self._names(from_date=str(today), to_date=str(today)))

    def test_near_deadline_filter(self):
        result = zatca_sending.get_sending_status(company=COMPANY, near_deadline=1)
        self.assertEqual([r['invoice'] for r in result['data']], ['_ZS-PENDING'])
        self.assertTrue(all(r['near_deadline'] for r in result['data']))
        self.assertEqual((result['total'], result['counts']), (1, {'sent': 0, 'not_sent': 1, 'failed': 0}))
        self.assertEqual(result['near_deadline'], 1)
        # with the other filters too
        self.assertEqual(self._names(near_deadline='1', status_group='sent'), [])
        self.assertEqual(self._names(near_deadline=1, invoice_type='Simplified'), ['_ZS-PENDING'])
        self.assertEqual(len(self._names(near_deadline=0)), 4)

    def test_oldest_first(self):
        def order(**filters):
            return [r['invoice'] for r in zatca_sending.get_sending_status(company=COMPANY, **filters)['data']]

        oldest = ['_ZS-NOSIAF', '_ZS-PENDING', '_ZS-FAILED', '_ZS-SENT']
        self.assertEqual(order(sort='oldest'), oldest)
        self.assertEqual(order(), oldest[::-1])  # newest first by default
        self.assertEqual(order(sort='newest'), oldest[::-1])
        self.assertEqual(order(sort='oldest', page_length=2, start=2), oldest[2:])
        with self.assertRaises(frappe.ValidationError):
            zatca_sending.get_sending_status(sort='name; drop table x')

    def test_pagination(self):
        first = zatca_sending.get_sending_status(company=COMPANY, page_length=2)
        self.assertEqual(len(first['data']), 2)
        self.assertEqual(first['page_length'], 2)
        self.assertEqual(
            zatca_sending.get_sending_status(page_length=10_000)['page_length'], zatca_sending.MAX_PAGE_LENGTH
        )

    def test_a_company_the_user_may_not_read_is_refused(self):
        with self.assertRaises(frappe.PermissionError):
            zatca_sending.get_sending_status(company='_ZS Not Mine')

    def test_bad_filters_are_refused(self):
        with self.assertRaises(frappe.ValidationError):
            zatca_sending.get_sending_status(status_group='bogus')
        with self.assertRaises(frappe.ValidationError):
            zatca_sending.get_sending_status(invoice_doctype='Journal Entry')

    def _log(self, name, siaf, invoice, code, message, at):
        doc = frappe.new_doc('ZATCA Integration Log')
        doc.name, doc.invoice_doctype, doc.invoice_reference = name, 'Sales Invoice', invoice
        doc.invoice_additional_fields_reference, doc.zatca_http_status_code = siaf, code
        doc.zatca_message, doc.status = message, zatca_sending.rules.integration_status_for(code)
        doc.creation = doc.modified = at
        doc.db_insert()

    def _rows(self):
        return {r['invoice']: r for r in zatca_sending.get_sending_status(company=COMPANY)['data']}

    def test_each_row_says_what_came_of_it_and_why(self):
        # What a site admin reads: cleared, reported, failed or waiting, and why, from ZATCA's latest answer on
        # record, with its rule codes and never its text
        now = now_datetime()
        rejected = (
            '{"validationResults": {"errorMessages": [{"code": "BR-KSA-17", "message": "Buyer Ahmad Street 5"},'
            ' {"code": "BR-CO-13", "message": "totals"}], "warningMessages": []}}'
        )
        self._log('_ZS-LOG-1', '_ZS-SIAF-FAILED', '_ZS-FAILED', 400, rejected, now - datetime.timedelta(hours=2))
        # the latest answer counts: ZATCA was busy, then refused the certificate
        self._log('_ZS-LOG-2', '_ZS-SIAF-PENDING', '_ZS-PENDING', 503, '{}', now - datetime.timedelta(hours=3))
        self._log('_ZS-LOG-3', '_ZS-SIAF-PENDING', '_ZS-PENDING', 401, '{}', now - datetime.timedelta(hours=1))
        self._log('_ZS-LOG-4', '_ZS-SIAF-SENT', '_ZS-SENT', 200, '{}', now - datetime.timedelta(hours=2))
        _invoice('_ZS-CLEARED', now - datetime.timedelta(hours=1))
        _siaf('_ZS-SIAF-CLEARED', '_ZS-CLEARED', 'Accepted with warnings', docstatus=1, transaction='0100000')
        warned = '{"validationResults": {"warningMessages": [{"code": "BR-KSA-08"}], "errorMessages": []}}'
        self._log('_ZS-LOG-5', '_ZS-SIAF-CLEARED', '_ZS-CLEARED', 202, warned, now - datetime.timedelta(minutes=50))

        rows = self._rows()
        seen = {
            name: (row['outcome'], row['reason_code'], row['rule_codes'], row['http_code'])
            for name, row in rows.items()
            if name.startswith('_ZS-')
        }
        self.assertEqual(
            seen,
            {
                '_ZS-SENT': ('reported', '', [], 200),
                '_ZS-CLEARED': ('cleared', 'warnings', ['BR-KSA-08'], 202),
                '_ZS-FAILED': ('failed', 'rejected', ['BR-KSA-17', 'BR-CO-13'], 400),
                '_ZS-PENDING': ('waiting', 'credentials_refused', [], 401),
                '_ZS-NOSIAF': ('waiting', 'not_sent_yet', [], None),
            },
        )
        self.assertEqual(rows['_ZS-FAILED']['reason'], 'ZATCA rejected the invoice; correct it and send it again')
        self.assertNotIn('Ahmad', str(rows['_ZS-FAILED']))  # ZATCA's text (it can carry the buyer) stays out
        self.assertEqual(rows['_ZS-SENT']['reason'], '')
        for row in rows.values():
            self.assertIn(row['reason_code'], zatca_sending.rules.REASON_CODES)

    def test_the_reason_is_in_the_readers_language(self):
        self._log('_ZS-LOG-6', '_ZS-SIAF-PENDING', '_ZS-PENDING', 0, '', now_datetime())
        with mock.patch.object(zatca_sending, '_', side_effect=lambda text: f'«{text}»'):
            row = self._rows()['_ZS-PENDING']
        self.assertEqual(row['reason_code'], 'no_answer')
        self.assertEqual(
            row['reason'], '«ZATCA did not answer, or its answer could not be read; it will be tried again»'
        )

    def test_one_invoices_reason_is_the_lists(self):
        # zatcareason A: the invoice screen's banner (zerone_business) says the same as the sending list's row
        now = now_datetime()
        rejected = '{"validationResults": {"errorMessages": [{"code": "BR-KSA-17", "message": "Buyer Ahmad"}]}}'
        self._log('_ZS-LOG-7', '_ZS-SIAF-FAILED', '_ZS-FAILED', 400, rejected, now - datetime.timedelta(hours=2))
        self._log('_ZS-LOG-8', '_ZS-SIAF-PENDING', '_ZS-PENDING', 429, '{}', now - datetime.timedelta(hours=1))
        rows = self._rows()
        for name in ('_ZS-SENT', '_ZS-PENDING', '_ZS-FAILED'):
            one = zatca_sending.invoice_reason('Sales Invoice', name)
            self.assertEqual(one, {key: rows[name][key] for key in one}, name)
        self.assertEqual(zatca_sending.invoice_reason('Sales Invoice', '_ZS-PENDING')['reason_code'], 'authority_busy')
        self.assertNotIn('Ahmad', str(zatca_sending.invoice_reason('Sales Invoice', '_ZS-FAILED')))
        self.assertEqual(zatca_sending.invoice_reason('Sales Invoice', '_ZS-NOSIAF')['reason'], '')  # no record


class TestReportingLimitAlert(_SendingTestCase):
    def test_alerts_once_per_invoice_past_the_threshold(self):
        now = now_datetime()
        _invoice('_ZS-OLD', now - datetime.timedelta(hours=21))
        _siaf('_ZS-SIAF-OLD', '_ZS-OLD', 'Ready For Batch')
        _invoice('_ZS-NEW', now - datetime.timedelta(hours=10))
        _siaf('_ZS-SIAF-NEW', '_ZS-NEW', 'Ready For Batch')
        _invoice('_ZS-STD', now - datetime.timedelta(hours=21))
        _siaf('_ZS-SIAF-STD', '_ZS-STD', 'Ready For Batch', transaction='0100000')  # standard: not a reporting case

        with (
            mock.patch.object(zatca_sending, 'alert_recipients', return_value=['Administrator']),
            mock.patch('frappe.desk.doctype.notification_log.notification_log.make_notification_logs') as notify,
        ):
            zatca_sending.alert_near_reporting_limit()
            zatca_sending.alert_near_reporting_limit()

        alerted = [c.args[0].document_name for c in notify.call_args_list if c.args[0].document_name.startswith('_ZS')]
        self.assertEqual(alerted, ['_ZS-OLD'])
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-OLD', 'deadline_alert_sent'), 1)
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-NEW', 'deadline_alert_sent'), 0)

    def _alerted(self):
        with (
            mock.patch.object(zatca_sending, 'alert_recipients', return_value=['Administrator']),
            mock.patch('frappe.desk.doctype.notification_log.notification_log.make_notification_logs') as notify,
        ):
            zatca_sending.alert_near_reporting_limit()
        return sorted(
            c.args[0].document_name for c in notify.call_args_list if c.args[0].document_name.startswith('_ZS')
        )

    def test_under_a_scheduled_mode_the_alert_waits_for_the_safety_net(self):
        now = now_datetime()
        _invoice('_ZS-21H', now - datetime.timedelta(hours=21))
        _siaf('_ZS-SIAF-21H', '_ZS-21H', 'Ready For Batch')
        _invoice('_ZS-23H', now - datetime.timedelta(hours=23))
        _siaf('_ZS-SIAF-23H', '_ZS-23H', 'Ready For Batch')
        for mode in ('At a set time', 'Every 24 hours'):
            frappe.db.delete('ZATCA Business Settings', {'name': '_ZS-ZBS'})
            for name in ('_ZS-SIAF-21H', '_ZS-SIAF-23H'):
                frappe.db.set_value(SIAF, name, 'deadline_alert_sent', 0)
            _business_settings('_ZS-ZBS', COMPANY, mode=mode)
            # the 21 h invoice is the safety net's to send; only the one still pending after it is alerted on
            self.assertEqual(self._alerted(), ['_ZS-23H'], mode)
            self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-21H', 'deadline_alert_sent'), 0, mode)
            row = frappe._dict(invoice_doctype='Sales Invoice', sales_invoice='_ZS-21H')
            self.assertTrue(zatca_sending.ModeResolver(now).near_reporting_limit(row), mode)  # the net sends it
        # under batches both are alerted on at 20 h
        frappe.db.set_value('ZATCA Business Settings', '_ZS-ZBS', 'sync_with_zatca', 'Batches')
        for name in ('_ZS-SIAF-21H', '_ZS-SIAF-23H'):
            frappe.db.set_value(SIAF, name, 'deadline_alert_sent', 0)
        self.assertEqual(self._alerted(), ['_ZS-21H', '_ZS-23H'])

    def test_one_failing_row_does_not_stop_the_rest(self):
        now = now_datetime()
        _invoice('_ZS-OLD-A', now - datetime.timedelta(hours=23))
        _siaf('_ZS-SIAF-OLD-A', '_ZS-OLD-A', 'Ready For Batch')
        _invoice('_ZS-OLD-B', now - datetime.timedelta(hours=21))
        _siaf('_ZS-SIAF-OLD-B', '_ZS-OLD-B', 'Ready For Batch')

        def notify(row, users, at):
            if row.invoice == '_ZS-OLD-A':
                raise RuntimeError('notification log full')

        with (
            mock.patch.object(zatca_sending, 'alert_recipients', return_value=['Administrator']),
            mock.patch.object(zatca_sending, '_notify', side_effect=notify) as notified,
        ):
            zatca_sending.alert_near_reporting_limit()

        tried = [c.args[0].invoice for c in notified.call_args_list if c.args[0].invoice.startswith('_ZS')]
        self.assertEqual(tried, ['_ZS-OLD-A', '_ZS-OLD-B'])
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-OLD-A', 'deadline_alert_sent'), 0)  # tried again later
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-OLD-B', 'deadline_alert_sent'), 1)


class TestUnclearedTaxInvoiceAlert(_SendingTestCase):
    """Owner D-20261124-1010 «z3 A»: the accounts users are alerted when a standard (B2B) tax invoice is still not
    cleared an hour after its issue: once per invoice, through the 24 hour alert's notification path."""

    def _answer(self, name, siaf, invoice, code, message, at):
        doc = frappe.new_doc('ZATCA Integration Log')
        doc.name, doc.invoice_doctype, doc.invoice_reference = name, 'Sales Invoice', invoice
        doc.invoice_additional_fields_reference, doc.zatca_http_status_code = siaf, code
        doc.zatca_message, doc.status = message, zatca_sending.rules.integration_status_for(code)
        doc.creation = doc.modified = at
        doc.db_insert()

    def _b2b(self, name, issued, status='Resend', created=None, docstatus=0, **kwargs):
        """A tax invoice issued at `issued` and its record, made at `created` (by default at the issue, as on
        submit)."""
        _invoice(name, issued)
        docstatus = 1 if status in zatca_sending.rules.FAILED_STATUSES else docstatus
        _siaf(f'{name}-SIAF', name, status, docstatus=docstatus, transaction='0100000', created=created or issued,
              **kwargs)

    def _alerts(self):
        with (
            mock.patch.object(zatca_sending, 'alert_recipients', return_value=['Administrator']),
            mock.patch('frappe.desk.doctype.notification_log.notification_log.make_notification_logs') as notify,
        ):
            zatca_sending.alert_uncleared_standard()
        sent = [c.args[0] for c in notify.call_args_list]
        return {log.document_name: log for log in sent if log.document_name[:3] == '_ZS'}

    def _flag(self, siaf):
        return frappe.db.get_value(SIAF, siaf, 'deadline_alert_sent')

    def test_a_tax_invoice_not_cleared_an_hour_after_issue_is_alerted_once_with_its_reason(self):
        now = now_datetime()
        self._b2b('_ZS-B2B-WAIT', now - datetime.timedelta(hours=2))
        self._answer('_ZS-LOG-WAIT', '_ZS-B2B-WAIT-SIAF', '_ZS-B2B-WAIT', 503, '<Invoice>secret xml</Invoice>', now)
        self._b2b('_ZS-B2B-REJ', now - datetime.timedelta(hours=3), 'Rejected')
        self._b2b('_ZS-B2B-SOON', now - datetime.timedelta(minutes=40))  # not an hour yet
        self._b2b('_ZS-B2B-OK', now - datetime.timedelta(hours=2), 'Accepted', docstatus=1)  # cleared
        _invoice('_ZS-B2C', now - datetime.timedelta(hours=2))  # simplified: the 24 hour alert's, not this one's
        _siaf('_ZS-SIAF-B2C', '_ZS-B2C', 'Ready For Batch', created=now - datetime.timedelta(hours=2))
        _siaf('_ZS-SIAF-OLD', '_ZS-B2B-REJ', 'Rejected', docstatus=1, transaction='0100000', latest=0,
              created=now - datetime.timedelta(hours=3))  # an older generation, corrected since

        alerts = self._alerts()
        self.assertEqual(sorted(alerts), ['_ZS-B2B-REJ', '_ZS-B2B-WAIT'])
        waiting = alerts['_ZS-B2B-WAIT']
        self.assertIn(zatca_sending.reason_words('authority_error'), waiting.subject)
        self.assertNotIn('xml', waiting.subject.lower())  # ZATCA's answer never goes into an alert
        self.assertEqual((waiting.type, waiting.document_type), ('Alert', 'Sales Invoice'))
        self.assertIn(f'{now - datetime.timedelta(hours=2):%d-%m-%Y %H:%M}', waiting.subject)  # Western digits
        self.assertIn(zatca_sending.reason_words('rejected'), alerts['_ZS-B2B-REJ'].subject)
        flags = [self._flag(s) for s in ('_ZS-B2B-WAIT-SIAF', '_ZS-B2B-REJ-SIAF', '_ZS-B2B-SOON-SIAF', '_ZS-SIAF-B2C')]
        self.assertEqual(flags, [1, 1, 0, 0])

        self.assertEqual(self._alerts(), {})  # once per invoice

    def test_the_hour_counts_from_the_record_too(self):
        # review of #30, B1: a record made just now is never «an hour old», whatever the invoice's posting time says
        now = now_datetime()
        just_made = now - datetime.timedelta(minutes=5)
        self._b2b('_ZS-B2B-BACK', now - datetime.timedelta(days=2), created=just_made)  # backdated, submitted now
        # Fix Rejection: the corrected record is new; the refused one stays behind it
        self._b2b('_ZS-B2B-FIX', now - datetime.timedelta(hours=3), created=just_made)
        _siaf('_ZS-SIAF-FIX-OLD', '_ZS-B2B-FIX', 'Rejected', docstatus=1, transaction='0100000', latest=0,
              created=now - datetime.timedelta(hours=3))
        # a prepayment is issued at its day's midnight
        yesterday = now - datetime.timedelta(days=1)
        _prepayment('_ZS-PE-NEW', yesterday)
        _siaf('_ZS-PE-NEW-SIAF', '_ZS-PE-NEW', 'Resend', transaction='0100000', doctype='Payment Entry',
              created=just_made)
        _prepayment('_ZS-PE-OLD', yesterday)
        _siaf('_ZS-PE-OLD-SIAF', '_ZS-PE-OLD', 'Resend', transaction='0100000', doctype='Payment Entry',
              created=now - datetime.timedelta(hours=2))

        self.assertEqual(sorted(self._alerts()), ['_ZS-PE-OLD'])

    def test_one_posted_long_ago_is_still_alerted_and_an_old_record_is_not(self):
        # review of #30, B1: the 7-day floor is on the record's creation
        now = now_datetime()
        self._b2b('_ZS-B2B-8D', now - datetime.timedelta(days=8), created=now - datetime.timedelta(hours=2))
        self._b2b('_ZS-B2B-OLD', now - datetime.timedelta(days=8))  # its record is 8 days old too: never alerted
        self.assertEqual(sorted(self._alerts()), ['_ZS-B2B-8D'])
        self.assertTrue(frappe.db.has_index(f'tab{SIAF}', 'creation'))  # the window is on an indexed column

    def test_a_zatca_outage_gives_the_company_one_alert_for_them_all(self):
        now = now_datetime()
        for n in range(4):
            self._b2b(f'_ZS-B2B-{n}', now - datetime.timedelta(hours=2 + n))

        alerts = self._alerts()
        self.assertEqual(list(alerts), ['_ZS-B2B-3'])  # one alert, on the oldest
        self.assertIn(': 4;', alerts['_ZS-B2B-3'].subject)  # how many, in the one alert
        self.assertEqual([self._flag(f'_ZS-B2B-{n}-SIAF') for n in range(4)], [1, 1, 1, 1])
        self.assertEqual(self._alerts(), {})

    def test_a_failing_alert_leaves_only_its_own_invoice_for_the_next_run(self):
        # review of #30, N2: an alert already made is flagged, even when the next one fails
        now = now_datetime()
        self._b2b('_ZS-B2B-A', now - datetime.timedelta(hours=3))
        self._b2b('_ZS-B2B-B', now - datetime.timedelta(hours=2))

        def notify(row, users, answer):
            if row.invoice == '_ZS-B2B-B':
                raise RuntimeError('notification log full')

        with (
            mock.patch.object(zatca_sending, 'alert_recipients', return_value=['Administrator']),
            mock.patch.object(zatca_sending, '_notify_uncleared', side_effect=notify) as notified,
        ):
            zatca_sending.alert_uncleared_standard()
        tried = [c.args[0].invoice for c in notified.call_args_list if c.args[0].invoice.startswith('_ZS')]
        self.assertEqual(tried, ['_ZS-B2B-A', '_ZS-B2B-B'])
        self.assertEqual([self._flag('_ZS-B2B-A-SIAF'), self._flag('_ZS-B2B-B-SIAF')], [1, 0])
        self.assertEqual(list(self._alerts()), ['_ZS-B2B-B'])

    def test_only_the_http_code_of_zatcas_answer_is_read(self):
        # review of #30, N5: the alert never loads ZATCA's text
        now = now_datetime()
        self._b2b('_ZS-B2B-A', now - datetime.timedelta(hours=2))
        with mock.patch.object(zatca_sending, '_latest_answers', wraps=zatca_sending._latest_answers) as read:
            self._alerts()
        self.assertEqual(read.call_args.kwargs, {'with_message': False})

    def test_the_24_hour_alert_still_leaves_tax_invoices_out_and_both_run_on_their_own(self):
        now = now_datetime()
        self._b2b('_ZS-B2B-21H', now - datetime.timedelta(hours=21))
        with (
            mock.patch.object(zatca_sending, 'alert_recipients', return_value=['Administrator']),
            mock.patch('frappe.desk.doctype.notification_log.notification_log.make_notification_logs') as notify,
        ):
            zatca_sending.alert_near_reporting_limit()
        self.assertFalse([c for c in notify.call_args_list if c.args[0].document_name[:3] == '_ZS'])
        self.assertEqual(list(self._alerts()), ['_ZS-B2B-21H'])
        cron = frappe.get_hooks('scheduler_events')['cron']
        self.assertIn('ksa_compliance.zatca_sending.alert_uncleared_standard', cron['*/10 * * * *'])


class TestRecordCreationIndex(ZeroneSiteTestCase):
    # review of PR 30 (APPROVE at af53db0a, a permanent addition): the alert's 7-day window reads the record's creation,
    # so the app itself makes sure that column has an index, not only Frappe v16's patch.
    def test_the_patch_is_registered_and_leaves_the_index_in_place(self):
        from ksa_compliance.patches import _2026_12_20_index_siaf_creation as patch

        patches = frappe.get_pymodule_path('ksa_compliance', 'patches.txt')
        with open(patches, encoding='utf-8') as handle:
            self.assertIn('ksa_compliance.patches._2026_12_20_index_siaf_creation', handle.read().split())
        with mock.patch.object(frappe.db, 'add_index', wraps=frappe.db.add_index) as add:
            patch.execute()
            patch.execute()  # runs again harmlessly
        add.assert_not_called()  # the site already has it (Frappe v16), so nothing is altered
        self.assertTrue(frappe.db.get_column_index(f'tab{SIAF}', 'creation', unique=False))

    def test_a_site_without_the_index_gets_frappes_own_one(self):
        from ksa_compliance.patches import _2026_12_20_index_siaf_creation as patch

        # No DDL here: an ALTER TABLE would end the test's savepoint. The lookups say «no index»; the add is watched.
        with (
            mock.patch.object(frappe.db, 'get_column_index', return_value=None),
            mock.patch.object(frappe.db, 'has_index', return_value=()),
            mock.patch.object(frappe.db, 'add_index') as add,
        ):
            patch.execute()
        add.assert_called_once_with(SIAF, ['creation'], index_name='creation')


class TestRealCompanyAndRecipientFilters(_SendingTestCase):
    """The company filter and the alert's recipients with real settings, users, roles and user permissions."""

    mock_companies = False
    A, B, C = COMPANY, '_ZS Company B', '_ZS Company C'

    def setUp(self):
        super().setUp()
        _business_settings('_ZS-ZBS-A', self.A)
        _business_settings('_ZS-ZBS-B', self.B, status='Revoked')
        _business_settings('_ZS-ZBS-C', self.C, enabled=0)
        self.users = []

    def tearDown(self):
        for user in self.users:
            frappe.cache.hdel('user_permissions', user)
        super().tearDown()

    def _user(self, email, *permissions, **kwargs):
        _user(email, **kwargs)
        for company, applicable_for in permissions:
            _company_permission(email, company, applicable_for)
        self.users.append(email)
        return email

    def _zs(self, companies):
        return [c for c in companies if c.startswith('_ZS')]

    def test_only_active_enabled_settings_are_listed(self):
        self.assertEqual(self._zs(zatca_sending._readable_zatca_companies('Sales Invoice')), [self.A])
        _invoice('_ZS-INV-A', now_datetime())
        _invoice('_ZS-INV-B', now_datetime(), company=self.B)
        listed = zatca_sending.get_sending_status(page_length=500)['data']
        names = [r['invoice'] for r in listed if r['invoice'].startswith('_ZS')]
        self.assertEqual(names, ['_ZS-INV-A'])
        with self.assertRaises(frappe.PermissionError):
            zatca_sending.get_sending_status(company=self.B)

    def test_company_user_permissions_limit_the_companies(self):
        _business_settings('_ZS-ZBS-D', '_ZS Company D')
        only_d = self._user('_zs-only-d@example.com', ('_ZS Company D', 'Sales Invoice'))
        both = self._user('_zs-both@example.com', (self.A, ''), ('_ZS Company D', ''))
        free = self._user('_zs-free@example.com')
        elsewhere = self._user('_zs-elsewhere@example.com', ('_ZS Company D', 'Payment Entry'))
        companies = zatca_sending._readable_zatca_companies
        self.assertEqual(self._zs(companies('Sales Invoice', only_d)), ['_ZS Company D'])
        self.assertEqual(self._zs(companies('Sales Invoice', both)), [self.A, '_ZS Company D'])
        self.assertEqual(self._zs(companies('Sales Invoice', free)), [self.A, '_ZS Company D'])
        # a permission for another doctype does not limit this one
        self.assertEqual(self._zs(companies('Sales Invoice', elsewhere)), [self.A, '_ZS Company D'])
        self.assertEqual(self._zs(companies('Payment Entry', elsewhere)), ['_ZS Company D'])

    def test_alert_recipients_follow_the_invoices_doctype(self):
        # Each user may read company A's invoices of one doctype only
        users = {}
        for doctype in zatca_sending.INVOICE_DOCTYPES:
            others = [d for d in zatca_sending.INVOICE_DOCTYPES if d != doctype]
            users[doctype] = self._user(
                f'_zs-{doctype.lower().replace(" ", "-")}@example.com',
                (self.A, doctype),
                *((self.B, other) for other in others),
            )
        self._user('_zs-no-role@example.com', roles=('Sales User',))
        self._user('_zs-disabled@example.com', enabled=0)
        self._user('_zs-website@example.com', user_type='Website User')
        self._user('_zs-system@example.com', roles=('System Manager',))
        for doctype in zatca_sending.INVOICE_DOCTYPES:
            recipients = [u for u in zatca_sending.alert_recipients(self.A, doctype) if u.startswith('_zs')]
            self.assertEqual(recipients, sorted([users[doctype], '_zs-system@example.com']), doctype)

    def test_the_not_cleared_alert_goes_to_the_accounts_users(self):
        # review of #30, N3 (owner «z3 A»: «the accounts users»): Accounts User or Accounts Manager of the company;
        # a System Manager by that role alone is not told. The 24 hour alert's recipients stay as they were.
        user = self._user('_zs-acc-user@example.com', roles=('Accounts User',))
        manager = self._user('_zs-acc-manager@example.com', roles=('Accounts Manager',))
        self._user('_zs-acc-elsewhere@example.com', ('_ZS Company D', ''), roles=('Accounts User',))
        self._user('_zs-sysman@example.com', roles=('System Manager',))
        recipients = []
        row = frappe._dict(
            siaf='_ZS-NONE', invoice='_ZS-INV', invoice_doctype='Sales Invoice', company=self.A,
            integration_status='Resend', last_attempt=None, issued_at=now_datetime(),
        )
        def notify(_row, users, _answer):
            recipients.extend(users)

        with (
            mock.patch.object(zatca_sending, 'find_uncleared_standard', return_value=[row]),
            mock.patch.object(zatca_sending, '_notify_uncleared', side_effect=notify),
            mock.patch.object(zatca_sending.openings, 'is_held', return_value=False),
        ):
            zatca_sending.alert_uncleared_standard()
        self.assertEqual([u for u in recipients if u.startswith('_zs')], sorted([user, manager]))
        day_alert = [u for u in zatca_sending.alert_recipients(self.A, 'Sales Invoice') if u.startswith('_zs')]
        self.assertEqual(day_alert, sorted([manager, '_zs-sysman@example.com']))

    def test_a_prepayment_alert_goes_to_who_may_read_prepayments(self):
        pe_user = self._user('_zs-pe@example.com', (self.A, 'Payment Entry'), (self.B, 'Sales Invoice'))
        si_user = self._user('_zs-si@example.com', (self.A, 'Sales Invoice'), (self.B, 'Payment Entry'))
        _prepayment('_ZS-PE-LATE', now_datetime() - datetime.timedelta(days=1))
        _siaf('_ZS-SIAF-PE-LATE', '_ZS-PE-LATE', 'Ready For Batch', doctype='Payment Entry')
        with mock.patch.object(zatca_sending, '_notify') as notify:
            zatca_sending.alert_near_reporting_limit()
        sent = {c.args[0].invoice: c.args[1] for c in notify.call_args_list}
        self.assertIn(pe_user, sent['_ZS-PE-LATE'])
        self.assertNotIn(si_user, sent['_ZS-PE-LATE'])


class TestZatcaAnswerIsKeptOnARealRollback(unittest.TestCase):
    """The real commit and rollback (no mocks of either): ZATCA answers 200, then submitting the document fails. The
    answer must stay stored, so no later run reports the invoice again. Its rows are committed and deleted again."""

    INVOICE, ROW = '_ZS-REAL-INV', '_ZS-REAL-SIAF'

    def setUp(self):
        if not frappe.flags.in_test:
            raise RuntimeError('Run these site tests through the Frappe test runner')
        self.addCleanup(frappe.set_user, frappe.session.user)
        frappe.set_user('Administrator')
        self._clean()
        self.addCleanup(self._clean)
        _invoice(self.INVOICE, now_datetime())
        _siaf(self.ROW, self.INVOICE, 'Ready For Batch')
        frappe.db.set_value(
            SIAF,
            self.ROW,
            {'invoice_xml': '<Invoice/>', 'uuid': '00000000-0000-4000-8000-000000000001', 'invoice_hash': 'aGFzaA=='},
            update_modified=False,
        )
        frappe.db.commit()

    def _clean(self):
        frappe.db.rollback()
        frappe.db.delete('ZATCA Integration Log', {'invoice_additional_fields_reference': self.ROW})
        frappe.db.delete(SIAF, {'name': self.ROW})
        frappe.db.delete('Sales Invoice', {'name': self.INVOICE})
        frappe.db.commit()

    def test_a_failing_submit_after_zatca_answered_keeps_the_answer(self):
        settings = mock.MagicMock(production_security_token='token', fatoora_server_url='https://zatca.invalid/')
        settings.get_password.return_value = 'secret'
        answer = mock.MagicMock(raw_response='{"reportingStatus": "REPORTED"}', status='REPORTED')
        with (
            mock.patch.object(siaf_module.ZATCABusinessSettings, 'for_invoice', return_value=settings),
            mock.patch.object(SalesInvoiceAdditionalFields, '_get_buyer_doc', return_value=None),
            mock.patch.object(siaf_module, '_get_invoice_type', return_value='Simplified'),
            mock.patch.object(siaf_module.api, 'report_invoice', return_value=(Ok(answer), 200)) as report,
            mock.patch.object(
                SalesInvoiceAdditionalFields, 'submit', side_effect=frappe.ValidationError('a hook refused')
            ),
        ):
            first = zatca_sending.send_pending(self.ROW)
            second = zatca_sending.send_pending(self.ROW)

        self.assertEqual(report.call_count, 1)  # never reported twice
        self.assertEqual((first['integration_status'], first['outcome']), ('Accepted', 'sent'))
        self.assertEqual(second['skipped'], 'not_pending')
        frappe.db.rollback()  # read what is committed
        self.assertEqual(frappe.db.get_value(SIAF, self.ROW, 'integration_status'), 'Accepted')
        self.assertTrue(frappe.db.get_value(SIAF, self.ROW, 'last_attempt'))
        logs = frappe.get_all(
            'ZATCA Integration Log',
            filters={'invoice_additional_fields_reference': self.ROW},
            fields=['status', 'zatca_http_status_code'],
        )
        self.assertEqual([(log.status, log.zatca_http_status_code) for log in logs], [('Accepted', 200)])


def _integration_log(name, invoice, siaf, doctype='Sales Invoice', status='Accepted'):
    doc = frappe.new_doc('ZATCA Integration Log')
    doc.name, doc.invoice_doctype, doc.invoice_reference, doc.invoice_additional_fields_reference, doc.status = (
        name,
        doctype,
        invoice,
        siaf,
        status,
    )
    doc.db_insert()


def _accept(doc):
    doc.integration_status = 'Accepted'
    frappe.db.set_value(SIAF, doc.name, {'integration_status': 'Accepted', 'docstatus': 1})
    return Ok('Invoice sent to ZATCA. Integration status: Accepted')


def _ask_to_wait(doc):
    """ZATCA answered 429 or 5xx: the submit path stores Resend and keeps the document a draft."""
    doc.integration_status = 'Resend'
    frappe.db.set_value(SIAF, doc.name, 'integration_status', 'Resend')
    return Ok('Invoice sent to ZATCA. Integration status: Resend')


def _deny(denied):
    def has_permission(doctype, ptype='read', doc=None, throw=False, **kwargs):
        if ptype == denied:
            if throw:
                raise frappe.PermissionError
            return False
        return True

    return has_permission


class TestStatusControls(_SendingTestCase):
    """The status list's new filters, search and sort, on top of the ones TestStatusList covers."""

    def setUp(self):
        super().setUp()
        now = now_datetime()
        _invoice('_ZS-SENT', now - datetime.timedelta(hours=2))
        _siaf('_ZS-SIAF-SENT', '_ZS-SENT', 'Accepted', docstatus=1)
        _integration_log('_ZS-LOG-SENT', '_ZS-SENT', '_ZS-SIAF-SENT')
        _invoice('_ZS-PENDING', now - datetime.timedelta(hours=21))
        _siaf('_ZS-SIAF-PENDING', '_ZS-PENDING', 'Resend')
        _invoice('_ZS-FAILED', now - datetime.timedelta(hours=3), customer='_ZS Other')
        _siaf('_ZS-SIAF-FAILED', '_ZS-FAILED', 'Rejected', docstatus=1, transaction='0100000')
        _integration_log('_ZS-LOG-FAILED', '_ZS-FAILED', '_ZS-SIAF-FAILED', status='Rejected')
        _invoice('_ZS-NOSIAF', now - datetime.timedelta(days=1))
        frappe.db.set_value('Sales Invoice', '_ZS-SENT', 'grand_total', 1000)
        frappe.db.set_value('Sales Invoice', '_ZS-NOSIAF', 'grand_total', 50)

    def _names(self, **filters):
        return sorted(
            r['invoice']
            for r in zatca_sending.get_sending_status(company=COMPANY, **filters)['data']
            if r['invoice'].startswith('_ZS-')
        )

    def _order(self, **filters):
        return [r['invoice'] for r in zatca_sending.get_sending_status(company=COMPANY, **filters)['data']]

    def test_integration_status_filter(self):
        self.assertEqual(self._names(integration_status='Resend'), ['_ZS-PENDING'])  # «ستُعاد المحاولة»
        self.assertEqual(self._names(integration_status='["Accepted", "Rejected"]'), ['_ZS-FAILED', '_ZS-SENT'])
        self.assertEqual(self._names(integration_status=['Corrected']), [])
        result = zatca_sending.get_sending_status(company=COMPANY, integration_status='Resend')
        self.assertEqual((result['total'], result['counts']), (1, {'sent': 0, 'not_sent': 1, 'failed': 0}))
        for bogus in ('Sent', "Resend' or '1'='1", '["Resend", "x"]'):
            with self.assertRaises(frappe.ValidationError, msg=bogus):
                zatca_sending.get_sending_status(integration_status=bogus)

    def test_attempted_filter(self):
        self.assertEqual(self._names(attempted=1), ['_ZS-FAILED', '_ZS-SENT'])
        self.assertEqual(self._names(attempted='0'), ['_ZS-NOSIAF', '_ZS-PENDING'])
        self.assertEqual(len(self._names(attempted='')), 4)
        with self.assertRaises(frappe.ValidationError):
            zatca_sending.get_sending_status(attempted='1 or 1=1')

    def test_amount_filter(self):
        self.assertEqual(self._names(min_amount='500'), ['_ZS-SENT'])
        self.assertEqual(self._names(max_amount=100), ['_ZS-NOSIAF'])
        self.assertEqual(self._names(min_amount=100, max_amount=200), ['_ZS-FAILED', '_ZS-PENDING'])
        for bad in ({'min_amount': 'abc'}, {'min_amount': 300, 'max_amount': 200}):
            with self.assertRaises(frappe.ValidationError, msg=bad):
                zatca_sending.get_sending_status(**bad)

    def test_search_by_number_or_customer(self):
        self.assertEqual(self._names(search='zs-fail'), ['_ZS-FAILED'])
        self.assertEqual(self._names(search='_ZS Other'), ['_ZS-FAILED'])  # customer
        self.assertEqual(len(self._names(search='_ZS')), 4)
        # LIKE wildcards are matched as text: «ZS_SENT» does not match «ZS-SENT», «%» matches no name
        self.assertEqual(self._names(search='ZS_SENT'), [])
        self.assertEqual(self._names(search='%'), [])
        # a hostile search is only text
        self.assertEqual(self._names(search="x' or '1'='1"), [])
        self.assertEqual(self._names(search='%(companies)s'), [])
        with self.assertRaises(frappe.ValidationError):
            zatca_sending.get_sending_status(search='x' * 141)

    def test_the_search_reaches_the_database_as_a_parameter(self):
        real_sql = frappe.db.sql
        with mock.patch.object(zatca_sending.frappe.db, 'sql', side_effect=real_sql) as sql:
            zatca_sending.get_sending_status(company=COMPANY, search="o'brien%")
        for call in sql.call_args_list:
            self.assertNotIn('brien', str(call.args[0]))
        params = [c.args[1] for c in sql.call_args_list if len(c.args) > 1 and isinstance(c.args[1], dict)]
        self.assertTrue(any(p.get('zs_search') == "%o'brien\\%%" for p in params))

    def test_order_by(self):
        self.assertEqual(self._order(order_by='amount_desc')[0], '_ZS-SENT')
        self.assertEqual(self._order(order_by='amount_asc')[0], '_ZS-NOSIAF')
        self.assertEqual(self._order(order_by='deadline')[0], '_ZS-PENDING')  # the only one with a deadline
        oldest = ['_ZS-NOSIAF', '_ZS-PENDING', '_ZS-FAILED', '_ZS-SENT']
        self.assertEqual(self._order(order_by='posting_asc'), oldest)
        self.assertEqual(self._order(order_by='posting_desc'), oldest[::-1])
        self.assertEqual(self._order(sort='oldest'), oldest)  # the old argument still works

    def test_order_by_is_a_whitelist(self):
        real_sql = frappe.db.sql
        for bad in ('grand_total desc', 'posting_date; drop table `tabSales Invoice`', '(select sleep(5))'):
            with mock.patch.object(zatca_sending.frappe.db, 'sql', side_effect=real_sql) as sql:
                with self.assertRaises(frappe.ValidationError, msg=bad):
                    zatca_sending.get_sending_status(order_by=bad)
            # Refused before the status query runs. Frappe may still read its own tables (the refusal's translation
            # loads DocType and Translation rows), so only queries on the invoices or the bad value itself count.
            ours = [
                c.args[0]
                for c in sql.call_args_list
                if 'Sales Invoice' in c.args[0]
                or 'Payment Entry' in c.args[0]
                or 'POS Invoice' in c.args[0]
                or bad in c.args[0]
            ]
            self.assertEqual(ours, [], bad)

    def test_new_filters_keep_the_permission_filtering(self):
        # The doctype's match conditions (user permissions, owner rules) still apply under every new filter
        hidden = " and (`tabSales Invoice`.name != '_ZS-FAILED')"
        with mock.patch('frappe.desk.reportview.get_match_cond', return_value=hidden):
            for filters in (
                {'search': '_ZS Other'},
                {'integration_status': 'Rejected'},
                {'attempted': 1},
                {'min_amount': 100, 'max_amount': 200},
                {'order_by': 'deadline'},
            ):
                self.assertNotIn('_ZS-FAILED', self._names(**filters), filters)
        # and a company the user may not read is refused whatever the filters
        with self.assertRaises(frappe.PermissionError):
            zatca_sending.get_sending_status(company='_ZS Not Mine', search='_ZS', order_by='amount_desc')
        # without read on the doctype nothing is listed
        with mock.patch.object(zatca_sending.frappe, 'has_permission', side_effect=_deny('read')):
            with self.assertRaises(frappe.PermissionError):
                zatca_sending.get_sending_status(search='_ZS')


class TestSendingPaused(_SendingTestCase):
    def setUp(self):
        super().setUp()
        _business_settings('_ZS-ZBS', COMPANY)
        _invoice('_ZS-INV-P1', now_datetime() - datetime.timedelta(hours=1))
        _siaf('_ZS-SIAF-P1', '_ZS-INV-P1', 'Resend', transaction='0100000')
        _invoice('_ZS-INV-P2', now_datetime() - datetime.timedelta(hours=1))
        _siaf('_ZS-SIAF-P2', '_ZS-INV-P2', 'Ready For Batch')

    def _paused(self):
        return frappe.db.get_value('ZATCA Business Settings', '_ZS-ZBS', 'sending_paused')

    def _run(self, **kwargs):
        sent = []

        def submit(doc):
            sent.append(doc.name)
            return _accept(doc)

        with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=submit):
            from ksa_compliance.background_jobs import sync_e_invoices

            sync_e_invoices(**kwargs)
        return [n for n in sent if n.startswith('_ZS-')]

    def test_a_zatca_manager_pauses_and_resumes(self):
        self.assertEqual(zatca_sending.set_sending_paused(COMPANY, 1), {'company': COMPANY, 'sending_paused': 1})
        self.assertEqual(self._paused(), 1)
        self.assertEqual(zatca_sending.set_sending_paused(COMPANY, '0')['sending_paused'], 0)
        self.assertEqual(self._paused(), 0)

    def test_only_a_zatca_manager_may_set_it(self):
        _user('_zs-accounts@example.com', roles=('Accounts Manager',))
        frappe.set_user('_zs-accounts@example.com')
        with self.assertRaises(frappe.PermissionError):
            zatca_sending.set_sending_paused(COMPANY, 1)
        # the role is checked on the server even when the settings' write permission would allow it
        with (
            mock.patch.object(zatca_sending.frappe, 'has_permission', return_value=True),
            self.assertRaises(frappe.PermissionError),
        ):
            zatca_sending.set_sending_paused(COMPANY, 1)
        frappe.set_user('Administrator')
        # and the role alone is not enough without write on that company's settings
        with (
            mock.patch.object(zatca_sending.frappe, 'has_permission', side_effect=_deny('write')),
            self.assertRaises(frappe.PermissionError),
        ):
            zatca_sending.set_sending_paused(COMPANY, 1)
        self.assertEqual(self._paused(), 0)

    def test_it_is_per_company(self):
        _business_settings('_ZS-ZBS-B', '_ZS Company B')
        with self.assertRaises(frappe.PermissionError):  # not among the user's companies
            zatca_sending.set_sending_paused('_ZS Company B', 1)
        with self.assertRaises(frappe.PermissionError):
            zatca_sending.set_sending_paused('_ZS Not Mine', 1)
        zatca_sending.set_sending_paused(COMPANY, 1)
        self.assertEqual(frappe.db.get_value('ZATCA Business Settings', '_ZS-ZBS-B', 'sending_paused'), 0)
        self.assertEqual(zatca_sending.get_sending_status(company=COMPANY)['paused_companies'], [COMPANY])

    def test_the_hourly_and_scheduled_jobs_skip_a_paused_company(self):
        self.assertIn('_ZS-SIAF-P1', self._run())  # not paused: the hourly job retries it
        frappe.db.set_value(SIAF, '_ZS-SIAF-P1', {'integration_status': 'Resend', 'docstatus': 0})
        zatca_sending.set_sending_paused(COMPANY, 1)
        self.assertEqual(self._run(), [])
        self.assertEqual(self._run(companies=[COMPANY]), [])
        # sending now by hand still sends
        with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=_accept):
            self.assertTrue(zatca_sending.send_now('_ZS-INV-P1')['sent'])

    def test_the_dispatcher_skips_a_paused_company(self):
        _business_settings('_ZS-ZBS-D1', '_ZS Due', mode='Every 24 hours')
        _business_settings('_ZS-ZBS-D2', '_ZS Due Paused', mode='Every 24 hours', paused=1)
        with mock.patch.object(zatca_sending.frappe, 'enqueue') as enqueue:
            zatca_sending.dispatch_scheduled_sending()
        companies = [c.kwargs['companies'][0] for c in enqueue.call_args_list]
        self.assertIn('_ZS Due', companies)
        self.assertNotIn('_ZS Due Paused', companies)

    def test_a_send_in_flight_is_not_paused(self):
        sent = []

        def submit(doc):
            # the manager pauses while this invoice is with ZATCA
            if not sent:
                zatca_sending.set_sending_paused(COMPANY, 1)
            sent.append(doc.name)
            return _accept(doc)

        with mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=submit):
            from ksa_compliance.background_jobs import sync_e_invoices

            sync_e_invoices(companies=[COMPANY])
        ours = [n for n in sent if n.startswith('_ZS-')]
        self.assertEqual(len(ours), 1)  # the next one waits
        self.assertEqual(frappe.db.get_value(SIAF, ours[0], 'integration_status'), 'Accepted')  # this one finished


class TestPauseHoldsSendOnSubmit(_SendingTestCase):
    """D-20261124-218, «Pause holds them too»: while a Live company is paused, a simplified invoice, a simplified
    prepayment and a fix-rejection regeneration are not sent on submit; standard ones are still cleared. Sending by
    hand still works (D-20261124-210)."""

    def _settings(self, paused):
        return frappe._dict(enable_zatca_integration=1, sync_with_zatca='Live', sending_paused=paused)

    def _new_siaf(self, transaction, name='_ZS-SIAF-HOLD'):
        siaf = mock.MagicMock(invoice_type_transaction=transaction)
        siaf.name = name
        return siaf

    def _invoice_submit(self, paused, transaction):
        invoice = frappe._dict(doctype='Sales Invoice', name='_ZS-HOLD', company=COMPANY, is_consolidated=0)
        with (
            mock.patch.object(si_hooks, '_should_enable_zatca_for_invoice', return_value=True),
            mock.patch.object(si_hooks.ZATCABusinessSettings, 'for_invoice', return_value=self._settings(paused)),
            mock.patch.object(
                si_hooks.SalesInvoiceAdditionalFields, 'create_for_invoice', return_value=self._new_siaf(transaction)
            ),
            mock.patch.object(si_hooks.ZATCAPrecomputedInvoice, 'for_invoice', return_value=None),
            mock.patch.object(si_hooks.frappe.utils.background_jobs, 'enqueue') as enqueue,
        ):
            si_hooks.create_sales_invoice_additional_fields_doctype(invoice, 'on_submit')
        return enqueue.called

    def _prepayment_submit(self, paused, transaction):
        entry = frappe._dict(doctype='Payment Entry', name='_ZS-PE-HOLD', company=COMPANY, custom_prepayment_invoice=1)
        with (
            mock.patch.object(pe_hooks.ZATCABusinessSettings, 'for_invoice', return_value=self._settings(paused)),
            mock.patch.object(
                pe_hooks.SalesInvoiceAdditionalFields, 'create_for_invoice', return_value=self._new_siaf(transaction)
            ),
            mock.patch.object(pe_hooks.frappe.utils.background_jobs, 'enqueue') as enqueue,
        ):
            pe_hooks.create_prepayment_invoice_additional_fields_doctype(entry, 'on_submit')
        return enqueue.called

    def _fix_rejection(self, paused, transaction):
        # fix_rejection only fixes a submitted, rejected row (ebc185cb), so the stand-in is one
        old = mock.MagicMock(
            precomputed_invoice=None, is_latest=1, sales_invoice='_ZS-HOLD', docstatus=1, integration_status='Rejected'
        )
        old.invoice_doctype = 'Sales Invoice'
        with (
            mock.patch.object(siaf_module.frappe, 'has_permission', return_value=True),
            mock.patch.object(siaf_module.frappe, 'get_doc', return_value=old),
            mock.patch.object(siaf_module.ZATCABusinessSettings, 'for_invoice', return_value=self._settings(paused)),
            mock.patch.object(
                siaf_module.SalesInvoiceAdditionalFields, 'create_for_invoice', return_value=self._new_siaf(transaction)
            ),
            mock.patch.object(siaf_module, 'get_link_to_form', return_value=''),
            mock.patch.object(siaf_module.frappe.utils.background_jobs, 'enqueue') as enqueue,
        ):
            siaf_module.fix_rejection('_ZS-SIAF-OLD')
        return enqueue.called

    def test_a_paused_live_company_holds_simplified_sends_on_submit(self):
        for submit in (self._invoice_submit, self._prepayment_submit, self._fix_rejection):
            self.assertTrue(submit(0, '0200000'), submit.__name__)  # not paused: Live sends at once
            self.assertFalse(submit(1, '0200000'), submit.__name__)  # paused: held

    def test_standard_invoices_are_still_cleared_while_paused(self):
        for submit in (self._invoice_submit, self._prepayment_submit, self._fix_rejection):
            self.assertTrue(submit(1, '0100000'), submit.__name__)


class TestSendAllDue(_SendingTestCase):
    def setUp(self):
        super().setUp()
        _business_settings('_ZS-ZBS', COMPANY)
        now = now_datetime()
        self.due = []
        for i in range(zatca_sending.BULK_LIMIT + 5):
            name = f'_ZS-DUE-{i:03d}'
            _invoice(name, now - datetime.timedelta(hours=10, minutes=i))
            _siaf(f'_ZS-SIAF-DUE-{i:03d}', name, ('Ready For Batch', 'Resend', 'Corrected')[i % 3])
            self.due.append(name)
        self.due.reverse()  # oldest first
        _invoice('_ZS-FINAL', now)
        _siaf('_ZS-SIAF-FINAL', '_ZS-FINAL', 'Accepted', docstatus=1)
        _invoice('_ZS-OTHER', now, company='_ZS Company B')
        _siaf('_ZS-SIAF-OTHER', '_ZS-OTHER', 'Ready For Batch')

    def _queue(self):
        with mock.patch('frappe.utils.background_jobs.enqueue', return_value=mock.MagicMock()) as enqueue:
            queued = zatca_sending.send_all_due(COMPANY)
        return queued, enqueue

    def test_queues_every_due_invoice_of_the_company_past_the_bulk_limit(self):
        queued, enqueue = self._queue()
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs['job_id'], zatca_sending._bulk_job_id(COMPANY))  # one run per company
        self.assertTrue(kwargs['deduplicate'])
        self.assertEqual([n for n in kwargs['invoices'] if n.startswith('_ZS-')], self.due)
        self.assertGreater(len(self.due), zatca_sending.BULK_LIMIT)
        self.assertEqual(queued['jobs'][0]['company'], COMPANY)

    def test_a_second_run_is_refused_while_one_is_queued_or_running(self):
        with mock.patch('frappe.utils.background_jobs.enqueue', return_value=None):
            with self.assertRaises(frappe.ValidationError):
                zatca_sending.send_all_due(COMPANY)

    def test_the_run_takes_the_company_lock(self):
        queued, _ = self._queue()
        with (
            zatca_sending._company_run_lock(COMPANY) as held,
            mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit,
        ):
            self.assertTrue(held)
            zatca_sending.send_all_due_job(queued['bulk_id'], COMPANY, self.due, 'Sales Invoice')
        submit.assert_not_called()
        status = zatca_sending.get_bulk_send_status(queued['bulk_id'])
        self.assertEqual((status['done'], status['sent'], status['failed']), (True, 0, len(self.due)))

    def test_only_a_zatca_manager_of_a_readable_company_may_start_it(self):
        with self.assertRaises(frappe.PermissionError):
            zatca_sending.send_all_due('_ZS Not Mine')
        _user('_zs-accounts@example.com', roles=('Accounts Manager',))
        frappe.set_user('_zs-accounts@example.com')
        with (
            mock.patch('frappe.utils.background_jobs.enqueue') as enqueue,
            mock.patch.object(zatca_sending.frappe, 'has_permission', return_value=True),
            self.assertRaises(frappe.PermissionError),
        ):
            zatca_sending.send_all_due(COMPANY)
        enqueue.assert_not_called()

    def test_the_submit_right_is_checked_per_invoice(self):
        queued, _ = self._queue()
        with (
            mock.patch.object(zatca_sending.frappe, 'has_permission', side_effect=_deny('submit')),
            mock.patch.object(SalesInvoiceAdditionalFields, 'submit_to_zatca') as submit,
        ):
            zatca_sending.send_all_due_job(queued['bulk_id'], COMPANY, self.due[:3], 'Sales Invoice')
        submit.assert_not_called()
        status = zatca_sending.get_bulk_send_status(queued['bulk_id'])
        self.assertEqual((status['sent'], status['failed']), (0, 3))

    def test_sends_through_the_locked_path_and_backs_off_when_zatca_asks_to_wait(self):
        queued, _ = self._queue()
        with mock.patch.object(
            SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=_ask_to_wait
        ) as submit:
            zatca_sending.send_all_due_job(queued['bulk_id'], COMPANY, self.due, 'Sales Invoice')
        self.assertEqual(submit.call_count, zatca_sending.rules.RUN_STOP_AFTER_RETRYING)
        status = zatca_sending.get_bulk_send_status(queued['bulk_id'])
        self.assertTrue(status['done'])
        self.assertEqual((status['sent'], status['retrying'], status['failed']), (0, len(self.due), 0))

    def test_sends_every_due_invoice(self):
        queued, _ = self._queue()
        with zatca_sending._send_lock('_ZS-SIAF-DUE-000'):  # another sender has this one in hand
            with mock.patch.object(
                SalesInvoiceAdditionalFields, 'submit_to_zatca', autospec=True, side_effect=_accept
            ) as submit:
                zatca_sending.send_all_due_job(queued['bulk_id'], COMPANY, self.due, 'Sales Invoice')
        self.assertEqual(submit.call_count, len(self.due) - 1)
        status = zatca_sending.get_bulk_send_status(queued['bulk_id'])
        self.assertEqual((status['done'], status['sent'], status['retrying']), (True, len(self.due) - 1, 1))


class _RealSubmitTestCase(_SendingTestCase):
    """The real submit path runs; only ZATCA's HTTP call and the invoice's XML and settings are stood in for."""

    def setUp(self):
        super().setUp()
        _invoice('_ZS-INV-1', now_datetime())
        _siaf('_ZS-SIAF-1', '_ZS-INV-1', 'Ready For Batch')
        settings = mock.MagicMock(
            security_token='token', production_security_token='token', fatoora_server_url='https://zatca.invalid'
        )
        settings.get_password.return_value = 'secret'
        for patcher in (
            mock.patch.object(siaf_module.ZATCABusinessSettings, 'for_invoice', return_value=settings),
            mock.patch.object(SalesInvoiceAdditionalFields, '_get_buyer_doc', return_value=None),
            mock.patch.object(SalesInvoiceAdditionalFields, 'get_signed_xml', return_value='<Invoice/>'),
            mock.patch.object(siaf_module, '_get_invoice_type', return_value='Simplified'),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def _zatca_answers(code):
        if code >= 300:
            return mock.patch.object(
                siaf_module.api,
                'report_invoice',
                return_value=(Err(ReportOrClearInvoiceError(response='{"code": "Invalid-token"}', error='')), code),
            )
        ok = ReportOrClearInvoiceResult(
            status='REPORTED', invoice_hash=None, cleared_invoice=None, warnings=[], errors=[], raw_response='{}'
        )
        return mock.patch.object(siaf_module.api, 'report_invoice', return_value=(Ok(ok), code))

    def _send(self, code, invoice='_ZS-INV-1'):
        with self._zatca_answers(code), mock.patch.object(siaf_module.frappe, 'log_error') as log_error:
            result = zatca_sending.send_now(invoice)
        return result, log_error


class TestRefusedCertificate(_RealSubmitTestCase):
    """ZR-468: ZATCA answering 401/403 (expired or revoked certificate, wrong secret) leaves the invoice pending under
    its own Error Log title, and it is sent once the certificate is fixed. 400 stays a final rejection."""

    def test_a_refused_certificate_leaves_the_invoice_pending(self):
        for code in (401, 403):
            frappe.db.set_value(SIAF, '_ZS-SIAF-1', {'integration_status': 'Ready For Batch', 'docstatus': 0})
            result, log_error = self._send(code)
            self.assertEqual(
                frappe.db.get_value(SIAF, '_ZS-SIAF-1', ['integration_status', 'docstatus']), ('Resend', 0), code
            )
            self.assertEqual(
                (result['sent'], result['outcome'], result['status_group']), (False, 'retrying', 'not_sent')
            )
            self.assertIn(f'HTTP {code}', result['message'])
            log_error.assert_called_once()
            self.assertEqual(log_error.call_args.kwargs['title'], 'ZATCA Certificate or Secret Refused')
            self.assertTrue(
                frappe.db.exists(
                    'ZATCA Integration Log',
                    {
                        'invoice_additional_fields_reference': '_ZS-SIAF-1',
                        'status': 'Resend',
                        'zatca_http_status_code': code,
                    },
                )
            )

    def test_it_is_sent_once_the_certificate_is_fixed(self):
        self._send(401)
        result, log_error = self._send(200)
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-1', ['integration_status', 'docstatus']), ('Accepted', 1))
        self.assertTrue(result['sent'])
        log_error.assert_not_called()

    def test_a_passing_trouble_keeps_the_old_title(self):
        result, log_error = self._send(503)
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-1', 'integration_status'), 'Resend')
        self.assertEqual(log_error.call_args.kwargs['title'], 'ZATCA Resend Error')
        self.assertNotIn('HTTP', result['message'])

    def test_a_refused_invoice_is_still_rejected(self):
        result, log_error = self._send(400)
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-1', ['integration_status', 'docstatus']), ('Rejected', 1))
        self.assertEqual(result['outcome'], 'failed')
        log_error.assert_not_called()


class TestRefusedCertificateBackOff(_RealSubmitTestCase):
    """ZR-963: a refused certificate or secret used to be tried again for every pending invoice in every hourly run
    (two log rows each, forever). Now a run tries one invoice of that sender and leaves the rest, and the next try
    waits longer after each refusal in a row; «send now» is never held back, and an accepted send ends the wait."""

    SENDER = f'company:{COMPANY}'
    SIAFS = ('_ZS-SIAF-1', '_ZS-SIAF-2')

    def setUp(self):
        super().setUp()
        _invoice('_ZS-INV-2', now_datetime())
        _siaf('_ZS-SIAF-2', '_ZS-INV-2', 'Ready For Batch')

    def _run(self, code, at):
        from ksa_compliance import background_jobs

        with (
            self._zatca_answers(code),
            mock.patch.object(siaf_module.frappe, 'log_error') as log_error,
            mock.patch.object(zatca_sending, 'now_datetime', return_value=at),
        ):
            background_jobs.sync_e_invoices()
        return log_error

    def _tries(self):
        """How many times ZATCA was asked about this test's invoices (one integration log row per answer)."""
        return frappe.db.count('ZATCA Integration Log', {'invoice_additional_fields_reference': ['in', self.SIAFS]})

    def _statuses(self):
        return sorted(frappe.db.get_value(SIAF, name, 'integration_status') for name in self.SIAFS)

    def test_a_run_tries_one_invoice_and_waits_longer_after_each_refusal(self):
        now = now_datetime()
        log_error = self._run(401, now)
        self.assertEqual(self._tries(), 1)
        log_error.assert_called_once()  # one Error Log for the sender, not one per invoice
        self.assertEqual(self._statuses(), ['Ready For Batch', 'Resend'])
        self.assertEqual(zatca_sending.sender_backoff(self.SENDER)['refusals'], 1)

        self._run(401, now + datetime.timedelta(minutes=30))  # inside the first hour: nothing is sent
        self.assertEqual(self._tries(), 1)
        second = now + datetime.timedelta(minutes=58)  # the next hourly run, a little early: one try
        self._run(401, second)
        self.assertEqual(self._tries(), 2)
        self.assertEqual(zatca_sending.sender_backoff(self.SENDER)['refusals'], 2)

        self._run(401, second + datetime.timedelta(hours=1))  # the wait is 2 hours now
        self.assertEqual(self._tries(), 2)
        self._run(401, second + datetime.timedelta(hours=2))
        self.assertEqual(self._tries(), 3)
        self.assertEqual(zatca_sending.sender_backoff(self.SENDER)['refusals'], 3)
        self.assertEqual(self._statuses(), ['Ready For Batch', 'Resend'])  # nothing lost, nothing final

    def test_send_now_is_never_held_back_and_an_accepted_send_ends_the_wait(self):
        self._run(401, now_datetime())
        result, _log_error = self._send(401, '_ZS-INV-2')  # the admin tries: ZATCA is asked
        self.assertEqual(self._tries(), 2)
        self.assertEqual((result['reason_code'], result['http_code']), ('credentials_refused', 401))
        # the toast's words (zatcareason A): the screens show them; they never read the code out of the message
        self.assertEqual(result['reason'], zatca_sending.reason_words('credentials_refused'))
        # a refusal during the wait does not add one (the steps follow time, not how many sends were made)
        self.assertEqual(zatca_sending.sender_backoff(self.SENDER)['refusals'], 1)

        result, _log_error = self._send(200, '_ZS-INV-2')  # the certificate is fixed
        self.assertTrue(result['sent'])
        self.assertEqual((result['reason_code'], result['http_code']), ('', 200))
        self.assertIsNone(zatca_sending.sender_backoff(self.SENDER))
        self._run(200, now_datetime())  # the next run sends the rest at once
        self.assertEqual(self._statuses(), ['Accepted', 'Accepted'])

    def test_a_passing_trouble_does_not_hold_the_sender_back(self):
        self._run(503, now_datetime())
        self.assertEqual(self._tries(), 2)  # both tried, as before: ZATCA's own trouble is not the sender's
        self.assertIsNone(zatca_sending.sender_backoff(self.SENDER))

    def test_a_standard_invoice_is_never_held(self):
        # review B1: the buyer needs a B2B invoice cleared; there are few, so each is tried in every run
        _invoice('_ZS-INV-B2B', now_datetime())
        _siaf('_ZS-SIAF-B2B', '_ZS-INV-B2B', 'Resend', transaction='0100000')
        now = now_datetime()
        self._run(401, now)
        self._run(401, now + datetime.timedelta(minutes=10))  # inside the wait
        b2b = frappe.db.count('ZATCA Integration Log', {'invoice_additional_fields_reference': '_ZS-SIAF-B2B'})
        self.assertEqual(b2b, 2)  # tried in both runs
        self.assertEqual(self._tries(), 1)  # the simplified ones: one try, then the wait

    def _save_unit(self, **values):
        """A real save of the unit (its validate and on_update doc_events run), as a renewal or a corrected secret
        is saved; its company and address are this test's stand-ins, so links and mandatory fields are not checked."""
        settings = frappe.get_doc('ZATCA Business Settings', '_ZS-UNIT')
        settings.update(values)
        settings.flags.ignore_mandatory = settings.flags.ignore_links = True
        settings.save(ignore_permissions=True)

    def _hold(self, sender):
        frappe.cache.set_value(zatca_sending._backoff_key(sender), {'refusals': 2, 'until': '2999-01-01T00:00:00'})

    def test_new_credentials_end_the_wait_and_the_next_run_sends_at_once(self):
        # review B1: a renewed certificate (ZATCA Business Settings saved with a new token) ends the wait
        _business_settings('_ZS-UNIT', COMPANY)
        sender = 'unit:_ZS-UNIT'
        # a record with no stored unit is its company's default unit's, as for_invoice chooses (review N4)
        legacy = frappe._dict(invoice_doctype='Sales Invoice', sales_invoice='_ZS-INV-1')
        self.assertEqual(zatca_sending.sender_of(legacy), sender)
        now = now_datetime()
        self._run(401, now)
        self.assertEqual(zatca_sending.sender_backoff(sender)['refusals'], 1)

        self._save_unit(seller_name='Another name')  # a save that brings no credential
        self.assertEqual(zatca_sending.sender_backoff(sender)['refusals'], 1)

        self._save_unit(production_security_token='renewed-token')
        self.assertIsNone(zatca_sending.sender_backoff(sender))
        self._run(200, now + datetime.timedelta(minutes=5))  # still inside the old wait: sent at once
        self.assertEqual(self._statuses(), ['Accepted', 'Accepted'])

    def test_a_corrected_secret_of_the_same_length_ends_the_wait(self):
        # review r2 R2: Frappe masks a Password field ('*' of its length) before on_update, so a corrected secret of
        # the same length looked unchanged there; validate flags it while it is still plain text
        _business_settings('_ZS-UNIT', COMPANY)
        sender = 'unit:_ZS-UNIT'
        self._save_unit(production_secret='old-secret-1')
        self._hold(sender)

        self._save_unit()  # loaded and saved again: the secret is the mask, nothing new
        self.assertEqual(zatca_sending.sender_backoff(sender)['refusals'], 2)

        self._save_unit(production_secret='new-secret-2')  # the same length, only the secret
        self.assertIsNone(zatca_sending.sender_backoff(sender))
        hooks = frappe.get_hooks('doc_events')['ZATCA Business Settings']
        self.assertIn('ksa_compliance.zatca_sending.flag_new_credentials', hooks['validate'])
        self.assertIn('ksa_compliance.zatca_sending.clear_backoff_on_new_credentials', hooks['on_update'])

    def test_a_device_gets_its_own_key_and_its_renewal_ends_its_wait(self):
        egs = frappe.new_doc('ZATCA EGS')
        egs.unit_common_name = '_ZS-DEVICE'
        self._hold('egs:_ZS-DEVICE')
        zatca_sending.flag_new_credentials(egs)  # a new device's credentials, as its validate sees them
        zatca_sending.clear_backoff_on_new_credentials(egs)
        self.assertIsNone(zatca_sending.sender_backoff('egs:_ZS-DEVICE'))
        hooks = frappe.get_hooks('doc_events')['ZATCA EGS']
        self.assertIn('ksa_compliance.zatca_sending.flag_new_credentials', hooks['validate'])
        self.assertIn('ksa_compliance.zatca_sending.clear_backoff_on_new_credentials', hooks['on_update'])

    def test_the_e_invoicing_sync_button_is_never_held(self):
        # review B2: the manual run a person starts sends like «send now»
        from ksa_compliance import background_jobs

        now = now_datetime()
        self._run(401, now)
        self.assertEqual(self._tries(), 1)
        with (
            self._zatca_answers(200),
            mock.patch.object(siaf_module.frappe, 'log_error'),
            mock.patch.object(zatca_sending, 'now_datetime', return_value=now + datetime.timedelta(minutes=5)),
        ):
            background_jobs.sync_e_invoices(ignore_backoff=True)
        self.assertEqual(self._statuses(), ['Accepted', 'Accepted'])

    def test_a_failing_sender_lookup_never_fails_a_send_that_happened(self):
        # review N2: ZATCA's answer is committed before the back-off is written; a lookup error must not hide it
        with mock.patch.object(zatca_sending, 'sender_of', side_effect=RuntimeError('lookup')):
            result, _log_error = self._send(200)
        self.assertTrue(result['sent'])
        self.assertEqual(frappe.db.get_value(SIAF, '_ZS-SIAF-1', 'integration_status'), 'Accepted')


class TestIntegrationDetailsReport(_SendingTestCase):
    """The desk report «Zatca Integration Details»: a chosen status used to list that status's invoices of every
    company and date («... AND (all) OR (one status)»), and the to date ran a day over."""

    def setUp(self):
        super().setUp()
        self.day = now_datetime().replace(hour=10, minute=0, second=0, microsecond=0) - datetime.timedelta(days=3)
        _invoice('_ZS-RPT-IN', self.day)
        _siaf('_ZS-SIAF-RPT-IN', '_ZS-RPT-IN', 'Rejected', docstatus=1)
        _invoice('_ZS-RPT-OTHER', self.day, company='_ZS Company B')
        _siaf('_ZS-SIAF-RPT-OTHER', '_ZS-RPT-OTHER', 'Rejected', docstatus=1)
        _invoice('_ZS-RPT-NEXT-DAY', self.day + datetime.timedelta(days=1))
        _siaf('_ZS-SIAF-RPT-NEXT-DAY', '_ZS-RPT-NEXT-DAY', 'Rejected', docstatus=1)
        _invoice('_ZS-RPT-OLD-GEN', self.day)
        _siaf('_ZS-SIAF-RPT-OLD-GEN', '_ZS-RPT-OLD-GEN', 'Rejected', docstatus=1, latest=0)
        _siaf('_ZS-SIAF-RPT-NEW-GEN', '_ZS-RPT-OLD-GEN', 'Accepted', docstatus=1)

    def _listed(self, status):
        return self._listed_for(COMPANY, status)

    def test_a_chosen_status_stays_in_the_company_the_dates_and_the_latest_record(self):
        self.assertEqual(self._listed('Rejected'), ['_ZS-RPT-IN'])
        self.assertEqual(self._listed('Accepted'), ['_ZS-RPT-OLD-GEN'])

    def test_all_lists_the_company_and_dates_only(self):
        self.assertEqual(self._listed('All'), ['_ZS-RPT-IN', '_ZS-RPT-OLD-GEN'])

    def _listed_for(self, company, status='Rejected'):
        from ksa_compliance.ksa_compliance.report.zatca_integration_details import zatca_integration_details as report

        day = str(self.day.date())
        filters = {
            'from_date_filter': day,
            'to_date_filter': day,
            'company_filter': company,
            'integration_status_filter': status,
        }
        _columns, data, *_rest = report.execute(filters)
        return sorted(row['invoice_id'] for row in data if row['invoice_id'].startswith('_ZS-RPT-'))

    def test_a_company_the_user_may_not_read_is_refused(self):
        # review B3: the query is raw SQL, so the chosen company is checked against the user's Company permissions
        user = '_zs-report@example.com'
        _user(user, ('Accounts Manager',))
        _company_permission(user, '_ZS Company B', 'Sales Invoice')
        frappe.set_user(user)
        self.addCleanup(frappe.set_user, 'Administrator')
        with self.assertRaises(frappe.PermissionError):
            self._listed_for(COMPANY)
        self.assertEqual(self._listed_for('_ZS Company B'), ['_ZS-RPT-OTHER'])
        with self.assertRaises(frappe.PermissionError):
            self._summary(COMPANY)  # the summary report reads the same way

    def _summary(self, company):
        from ksa_compliance.ksa_compliance.report.zatca_integration_summary import zatca_integration_summary as report

        day = str(self.day.date())
        filters = {'from_date_filter': day, 'to_date_filter': day, 'company_filter': company}
        _columns, data, *_rest = report.execute(filters)
        return {row['integration_status']: row['records_count'] for row in data}

    def test_the_summary_counts_the_chosen_days_only(self):
        # the to date ran a day over here too; the next day's rejection is not counted
        self.assertEqual(self._summary(COMPANY), {'Rejected': 1, 'Accepted': 1})

    def test_a_delivery_charge_is_no_vat_in_either_report(self):
        # D-20261223-909: 11.25 of VAT and a delivery charge of 10.00 were one «VAT» of 21.25 in both
        vat, delivery = '_ZS VAT 15% - Z', '_ZS Delivery - Z'
        _account(vat, 'Tax', 'Liability')
        _account(delivery, 'Income Account', 'Income')
        self.addCleanup(frappe.clear_document_cache, 'Account', vat)
        self.addCleanup(frappe.clear_document_cache, 'Account', delivery)
        _taxes('_ZS-RPT-IN', ('VAT 15%', vat, 11.25, 15), ('رسوم توصيل', delivery, 10, 0))
        _taxes('_ZS-RPT-OLD-GEN', ('VAT 15%', vat, 4.5, 15))
        self.assertEqual(self._vat('details', 'invoice_id'), {'_ZS-RPT-IN': 11.25, '_ZS-RPT-OLD-GEN': 4.5})
        self.assertEqual(self._vat('summary', 'integration_status'), {'Rejected': 11.25, 'Accepted': 4.5})

    def _vat(self, which, by):
        """The «VAT» column of one of the two reports on the day, by its rows' `by`."""
        name = f'zatca_integration_{which}'
        report = frappe.get_module(f'ksa_compliance.ksa_compliance.report.{name}.{name}')
        day = str(self.day.date())
        days = {'from_date_filter': day, 'to_date_filter': day}
        filters = {**days, 'company_filter': COMPANY, 'integration_status_filter': 'All'}
        _columns, data, *_rest = report.execute(filters)
        return {row[by]: float(row['total_taxes_and_charges']) for row in data}
