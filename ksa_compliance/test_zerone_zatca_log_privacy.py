"""ZR-2707: ZATCA's answer is never written to the ksa log (a clearance answer carries the whole cleared invoice); the
integration log keeps it. ZR-2708: the XML and PDF/A-3 downloads check the record itself, so user permissions apply.
ZR-2709: an invoice's ZATCA status only for whoever may read that invoice; a missing or refused one answers alike.
ZR-2710: the device XML download checks the record. ZR-2711: the PDF/A-3 needs print on the invoice, as its doctype.
ZR-2712: fixing a rejection needs submit on the invoice. ZR-2713, ZR-2714: no answer body in the other logs.
ZATCA is never called: requests.post is stood in for with a real requests Response. On ZeroneSiteTestCase, not
FrappeTestCase: see zerone_test_support.py."""

import base64
import json
from unittest import mock

import frappe
import requests
from frappe.utils import now_datetime

from ksa_compliance import zatca_api as api
from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields import (
    sales_invoice_additional_fields as siaf_module,
)
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

SIAF = 'Sales Invoice Additional Fields'
# Stands for the invoice data a clearance answer carries; it must never reach the log file
BUYER = '_ZL buyer street 12'
CLEARED = base64.b64encode(f'<Invoice><cbc:ID>_ZL-INV</cbc:ID><Buyer>{BUYER}</Buyer></Invoice>'.encode()).decode()


def _response(status, text):
    response = requests.models.Response()
    response.status_code, response._content = status, text.encode('utf-8')
    response.url, response.reason, response.encoding = 'https://zatca.invalid/invoices/clearance/single', 'X', 'utf-8'
    return response


class TestZatcasAnswerIsNotLogged(ZeroneSiteTestCase):
    def _clear(self, response):
        with (
            mock.patch.object(api.requests, 'post', return_value=response),
            mock.patch.object(api, 'logger') as logger,
        ):
            result, code = api.clear_invoice(
                server='https://zatca.invalid/',
                invoice_xml='<Invoice/>',
                invoice_uuid='uuid',
                invoice_hash='hash',
                security_token='token',
                secret='secret',
                mode=api.ZatcaSendMode.Production,
            )
        logged = '\n'.join(str(call) for call in logger.mock_calls)
        return result, code, logged

    def _assert_not_logged(self, logged, *texts):
        for text in texts:
            self.assertNotIn(text, logged)

    def test_a_duplicate_answer_carrying_the_cleared_invoice_is_not_logged(self):
        body = json.dumps({'clearanceStatus': 'NOT_CLEARED', 'clearedInvoice': CLEARED})
        result, code, logged = self._clear(_response(409, body))
        self.assertEqual(code, 409)
        self._assert_not_logged(logged, CLEARED, 'clearedInvoice', BUYER)
        self.assertIn('HTTP 409', logged)
        # the answer itself still reaches the caller, which keeps it in the integration log
        self.assertEqual(result.err_value.response, body)

    def test_a_rejection_logs_zatcas_error_codes_but_not_its_answer(self):
        body = json.dumps(
            {
                'validationResults': {'errorMessages': [{'code': 'BR-KSA-08', 'message': 'Seller id missing'}]},
                'clearedInvoice': CLEARED,
            }
        )
        _result, code, logged = self._clear(_response(400, body))
        self.assertEqual(code, 400)
        self.assertIn('BR-KSA-08', logged)
        self._assert_not_logged(logged, CLEARED, 'validationResults')

    def test_an_ok_answer_that_cannot_be_read_is_not_logged(self):
        _result, _code, logged = self._clear(_response(200, f'not json {BUYER}'))
        self._assert_not_logged(logged, BUYER)

    def test_a_csid_error_that_is_the_answer_itself_is_not_logged(self):
        with (
            mock.patch.object(api.requests, 'post', return_value=_response(502, f'<html>{BUYER}</html>')),
            mock.patch.object(api, 'logger') as logger,
        ):
            result, _code = api.get_compliance_csid('https://zatca.invalid/', 'csr', 'otp')
        self.assertIn(BUYER, result.err_value)  # still shown to whoever onboards, as before
        self._assert_not_logged('\n'.join(str(call) for call in logger.mock_calls), BUYER)

    def test_loggable_error_keeps_short_parsed_messages(self):
        self.assertEqual(api.loggable_error('Invalid OTP', _response(400, '{"errors": ["Invalid OTP"]}')), 'Invalid OTP')
        self.assertEqual(len(api.loggable_error('x' * 5000, None)), api.MAX_LOGGED_ERROR)
        self.assertEqual(api.loggable_response(None), 'none')


class TestDownloadsCheckTheRecord(ZeroneSiteTestCase):
    USER = '_zl-reader@example.invalid'

    def setUp(self):
        super().setUp()
        for unit in ('_ZL-UNIT-A', '_ZL-UNIT-B'):
            doc = frappe.new_doc('ZATCA Business Settings')
            doc.name, doc.company, doc.status = unit, '_ZL Company', 'Active'
            doc.db_insert()
            invoice = frappe.new_doc('Sales Invoice')
            invoice.name, invoice.company, invoice.customer = f'{unit}-INV', '_ZL Company', '_ZL Customer'
            invoice.posting_date, invoice.docstatus = now_datetime().date(), 1
            invoice.db_insert()
            siaf = frappe.new_doc(SIAF)
            siaf.name, siaf.sales_invoice, siaf.invoice_doctype = f'{unit}-SIAF', f'{unit}-INV', 'Sales Invoice'
            siaf.business_settings, siaf.docstatus, siaf.invoice_xml = unit, 1, f'<Invoice>{unit}</Invoice>'
            siaf.db_insert()

        # System Manager reads the records; Accounts User reads and prints the invoices (both checked since r3)
        _user(self.USER, 'System Manager', 'Accounts User')
        permission = frappe.new_doc('User Permission')
        permission.name = f'{self.USER}-unit-a'
        permission.user, permission.allow, permission.for_value = self.USER, 'ZATCA Business Settings', '_ZL-UNIT-A'
        permission.apply_to_all_doctypes, permission.hide_descendants = 1, 0
        permission.db_insert()
        frappe.cache.hdel('user_permissions', self.USER)
        self.addCleanup(frappe.cache.hdel, 'user_permissions', self.USER)
        frappe.set_user(self.USER)

    def tearDown(self):
        frappe.local.message_log = []
        super().tearDown()

    def test_a_record_the_user_may_read_downloads(self):
        siaf_module.download_xml('_ZL-UNIT-A-SIAF')
        self.assertEqual(frappe.response.filecontent, '<Invoice>_ZL-UNIT-A</Invoice>')

    def test_a_record_outside_the_users_permissions_is_refused(self):
        with self.assertRaises(frappe.PermissionError):
            siaf_module.download_xml('_ZL-UNIT-B-SIAF')
        with (
            self.assertRaises(frappe.PermissionError),
            mock.patch.object(siaf_module, 'convert_to_pdf_a3_b') as convert,
        ):
            siaf_module.download_zatca_pdf('_ZL-UNIT-B-SIAF')
        convert.assert_not_called()


class TestTheStatusNeedsTheInvoice(ZeroneSiteTestCase):
    """ZR-2709: the ZATCA status of an invoice, as the Sales Invoice and Payment Entry forms show it, only for whoever
    may read that invoice; a normal user who reads it (no right on the record doctype) still sees it."""

    USER = '_zl-clerk@example.invalid'

    def setUp(self):
        super().setUp()
        for company in ('_ZL Company', '_ZL Other Company'):
            invoice = frappe.new_doc('Sales Invoice')
            invoice.name, invoice.company, invoice.customer = f'{company}-INV', company, '_ZL Customer'
            invoice.posting_date, invoice.docstatus = now_datetime().date(), 1
            invoice.db_insert()
            siaf = frappe.new_doc(SIAF)
            siaf.name, siaf.sales_invoice, siaf.invoice_doctype = f'{company}-SIAF', f'{company}-INV', 'Sales Invoice'
            siaf.integration_status, siaf.docstatus, siaf.is_latest = 'Accepted', 1, 1
            siaf.db_insert()

        user = frappe.new_doc('User')
        user.name = user.email = self.USER
        user.first_name, user.enabled, user.user_type = 'clerk', 1, 'System User'
        user.db_insert()
        role = frappe.new_doc('Has Role')
        role.name, role.parent, role.parenttype, role.parentfield, role.idx, role.role = (
            f'{self.USER}-Accounts User', self.USER, 'User', 'roles', 1, 'Accounts User'
        )
        role.db_insert()
        permission = frappe.new_doc('User Permission')
        permission.name = f'{self.USER}-company'
        permission.user, permission.allow, permission.for_value = self.USER, 'Company', '_ZL Company'
        permission.apply_to_all_doctypes, permission.hide_descendants = 1, 0
        permission.db_insert()
        frappe.cache.hdel('user_permissions', self.USER)
        self.addCleanup(frappe.cache.hdel, 'user_permissions', self.USER)
        frappe.set_user(self.USER)

    def tearDown(self):
        frappe.local.message_log = []
        super().tearDown()

    def test_a_user_who_reads_the_invoice_sees_its_status(self):
        self.assertFalse(frappe.has_permission(SIAF, 'read'))  # no right on the record doctype is needed
        siaf_module.get_zatca_integration_status('_ZL Company-INV', 'Sales Invoice')
        self.assertEqual(frappe.response['integration_status'], 'Accepted')

    def _status(self, name):
        frappe.response['integration_status'] = 'unset'
        frappe.local.message_log = []
        siaf_module.get_zatca_integration_status(name, 'Sales Invoice')  # never raises for a name
        return frappe.response['integration_status'], list(frappe.local.message_log)

    def test_another_companys_invoice_gets_no_status(self):
        self.assertEqual(self._status('_ZL Other Company-INV'), ('', []))

    def test_a_new_unsaved_invoice_gets_no_status_and_no_error(self):
        # Review r2 B1: the form's refresh of a new invoice asked with its temporary name and got «not found»
        self.assertEqual(self._status('new-sales-invoice-zl1'), ('', []))

    def test_a_missing_name_and_a_refused_one_answer_alike(self):
        self.assertEqual(self._status('_ZL No Such-INV'), self._status('_ZL Other Company-INV'))

    def test_only_the_three_invoice_doctypes(self):
        with self.assertRaises(frappe.PermissionError):
            siaf_module.get_zatca_integration_status(self.USER, 'User')


def _user(email, *roles):
    user = frappe.new_doc('User')
    user.name = user.email = email
    user.first_name, user.enabled, user.user_type = email.split('@')[0], 1, 'System User'
    user.db_insert()
    for idx, role in enumerate(roles, start=1):
        has_role = frappe.new_doc('Has Role')
        has_role.name, has_role.parent, has_role.parenttype, has_role.parentfield, has_role.idx, has_role.role = (
            f'{email}-{role}', email, 'User', 'roles', idx, role
        )
        has_role.db_insert()


def _user_permission(user, allow, value):
    permission = frappe.new_doc('User Permission')
    permission.name = f'{user}-{allow}-{value}'
    permission.user, permission.allow, permission.for_value = user, allow, value
    permission.apply_to_all_doctypes, permission.hide_descendants = 1, 0
    permission.db_insert()
    frappe.cache.hdel('user_permissions', user)


def _sales_invoice(name, doctype='Sales Invoice'):
    invoice = frappe.new_doc(doctype)
    invoice.name, invoice.company, invoice.customer = name, '_ZL Company', '_ZL Customer'
    invoice.posting_date, invoice.docstatus = now_datetime().date(), 1
    invoice.db_insert()


def _siaf_for(name, invoice, doctype='Sales Invoice', status='Accepted'):
    siaf = frappe.new_doc(SIAF)
    siaf.name, siaf.sales_invoice, siaf.invoice_doctype = name, invoice, doctype
    siaf.integration_status, siaf.docstatus, siaf.is_latest = status, 1, 1
    siaf.invoice_xml = f'<Invoice>{invoice}</Invoice>'
    siaf.db_insert()


class _OneInvoiceUser(ZeroneSiteTestCase):
    """A System Manager (read on the ksa records) and Accounts User (read, print and submit on invoices) whose user
    permissions allow one Sales Invoice, _ZL-A-INV: a refusal of _ZL-B-INV comes from that permission only."""

    USER = '_zl-one-invoice@example.invalid'

    def setUp(self):
        super().setUp()
        for name in ('_ZL-A-INV', '_ZL-B-INV'):
            _sales_invoice(name)
        _user(self.USER, 'System Manager', 'Accounts User')
        _user_permission(self.USER, 'Sales Invoice', '_ZL-A-INV')
        self.addCleanup(frappe.cache.hdel, 'user_permissions', self.USER)

    def tearDown(self):
        frappe.local.message_log = []
        super().tearDown()


class TestPrecomputedDownloadChecksTheRecord(_OneInvoiceUser):
    """ZR-2710: the device XML download checks the record, so its user permissions apply."""

    def setUp(self):
        super().setUp()
        for invoice in ('_ZL-A-INV', '_ZL-B-INV'):
            doc = frappe.new_doc('ZATCA Precomputed Invoice')
            doc.name, doc.sales_invoice, doc.invoice_xml = f'{invoice}-PRE', invoice, f'<Invoice>{invoice}</Invoice>'
            doc.db_insert()
        frappe.set_user(self.USER)

    def test_another_invoices_device_xml_is_refused(self):
        from ksa_compliance.ksa_compliance.doctype.zatca_precomputed_invoice import zatca_precomputed_invoice

        zatca_precomputed_invoice.download_xml('_ZL-A-INV-PRE')
        self.assertEqual(frappe.response.filecontent, '<Invoice>_ZL-A-INV</Invoice>')
        with self.assertRaises(frappe.PermissionError):
            zatca_precomputed_invoice.download_xml('_ZL-B-INV-PRE')


class TestTheXmlChecksTheInvoice(_OneInvoiceUser):
    """ZR-2708, review r3 B1: the record's invoice is a dynamic link, so the record check never sees a user permission
    on it; the XML download asks for read on the invoice itself."""

    def setUp(self):
        super().setUp()
        _siaf_for('_ZL-A-SIAF', '_ZL-A-INV')
        _siaf_for('_ZL-B-SIAF', '_ZL-B-INV')

    def test_the_users_invoice_is_served_and_another_is_refused(self):
        frappe.set_user(self.USER)
        siaf_module.download_xml('_ZL-A-SIAF')
        self.assertEqual(frappe.response.filecontent, '<Invoice>_ZL-A-INV</Invoice>')
        frappe.response.filecontent = None
        with self.assertRaises(frappe.PermissionError):
            siaf_module.download_xml('_ZL-B-SIAF')
        self.assertIsNone(frappe.response.filecontent)

    def test_a_record_without_its_invoice_doctype_is_refused(self):
        # Review r3 N1: both links are required; a damaged record is refused, never checked at the doctype level
        frappe.db.set_value(SIAF, '_ZL-A-SIAF', 'invoice_doctype', '', update_modified=False)
        with self.assertRaises(frappe.PermissionError):
            siaf_module.download_xml('_ZL-A-SIAF')  # even as Administrator
        with self.assertRaises(frappe.PermissionError):
            siaf_module.fix_rejection('_ZL-A-SIAF')


class TestThePdfChecksTheInvoice(_OneInvoiceUser):
    """ZR-2711: the PDF/A-3 prints the invoice, so it needs the print right on that invoice, and prints its doctype."""

    def _pdf(self, record):
        with (
            mock.patch.object(siaf_module.ZATCABusinessSettings, 'for_invoice', return_value=frappe._dict(
                company='_ZL Company', zatca_cli_path='cli', java_home=None)),
            mock.patch.object(siaf_module.frappe, 'get_print') as get_print,
            mock.patch.object(siaf_module, 'get_file_data_from_writer', return_value=b'%PDF'),
            mock.patch.object(siaf_module, 'convert_to_pdf_a3_b', return_value=__file__) as convert,
        ):
            siaf_module.download_zatca_pdf(record)
        return get_print, convert

    def test_an_invoice_the_user_may_print_is_printed(self):
        _siaf_for('_ZL-A-SIAF', '_ZL-A-INV')
        frappe.set_user(self.USER)
        get_print, convert = self._pdf('_ZL-A-SIAF')
        self.assertEqual(get_print.call_args.args[:2], ('Sales Invoice', '_ZL-A-INV'))
        convert.assert_called_once()

    def test_an_invoice_the_user_may_not_print_is_refused_before_printing(self):
        _siaf_for('_ZL-B-SIAF', '_ZL-B-INV')  # the record itself is readable: its invoice is a dynamic link
        frappe.set_user(self.USER)
        with self.assertRaises(frappe.PermissionError):
            self._pdf('_ZL-B-SIAF')

    def test_a_pos_invoice_is_printed_as_a_pos_invoice(self):
        _sales_invoice('_ZL-POS-INV', doctype='POS Invoice')
        _siaf_for('_ZL-POS-SIAF', '_ZL-POS-INV', doctype='POS Invoice')
        get_print, convert = self._pdf('_ZL-POS-SIAF')  # as Administrator
        self.assertEqual(get_print.call_args.args[:2], ('POS Invoice', '_ZL-POS-INV'))
        self.assertEqual(get_print.call_args.kwargs['doc'].doctype, 'POS Invoice')
        convert.assert_called_once()


class TestFixRejectionChecksTheInvoice(_OneInvoiceUser):
    """ZR-2712: fixing a rejection needs the submit right on the invoice itself, before anything is made or sent."""

    def test_another_invoice_is_refused_and_nothing_is_made(self):
        _siaf_for('_ZL-B-SIAF', '_ZL-B-INV', status='Rejected')
        frappe.set_user(self.USER)
        with (
            self.assertRaises(frappe.PermissionError),
            mock.patch.object(siaf_module.SalesInvoiceAdditionalFields, 'create_for_invoice') as create,
            mock.patch.object(siaf_module.frappe.utils.background_jobs, 'enqueue') as enqueue,
        ):
            siaf_module.fix_rejection('_ZL-B-SIAF')
        create.assert_not_called()
        enqueue.assert_not_called()


class TestNoBodyInTheOtherLogs(ZeroneSiteTestCase):
    """ZR-2713 (the compliance check's Error Log) and ZR-2714 (the feedback mail's answer in the ksa log)."""

    def test_the_compliance_log_keeps_the_answers_codes_not_the_answer(self):
        from ksa_compliance import compliance_checks

        answer = json.dumps(
            {'clearanceStatus': 'CLEARED', 'clearedInvoice': CLEARED, 'validationResults': {'warningMessages': [
                {'code': 'BR-KSA-F-06', 'message': 'Rounding'}]}}
        )
        logged = compliance_checks._answer_for_log(answer)
        self.assertNotIn(CLEARED, logged)
        self.assertIn('BR-KSA-F-06', logged)
        self.assertEqual(compliance_checks._answer_for_log(None), 'ZATCA answer: none')

    def test_the_feedback_services_answer_is_not_logged(self):
        from ksa_compliance import customer_feedback

        company = frappe.new_doc('Company')
        company.name = company.company_name = '_ZL Feedback Company'
        company.abbr, company.default_currency, company.country = '_ZLF', 'SAR', 'Saudi Arabia'
        company.db_insert()
        with (
            mock.patch.object(customer_feedback.requests, 'post', return_value=_response(500, f'<p>{BUYER}</p>')),
            mock.patch.object(customer_feedback, 'logger') as logger,
            mock.patch.object(customer_feedback.frappe, 'log_error'),
        ):
            customer_feedback.send_feedback_email('_ZL Feedback Company', 'subject', 'description')
        self.assertNotIn(BUYER, '\n'.join(str(call) for call in logger.mock_calls))
