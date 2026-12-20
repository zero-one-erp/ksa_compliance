"""ZR-2707: ZATCA's answer is never written to the ksa log (a clearance answer carries the whole cleared invoice); the
integration log keeps it. ZR-2708: the XML and PDF/A-3 downloads check the record itself, so user permissions apply.
ZR-2709: an invoice's ZATCA status only for whoever may read that invoice.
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

        user = frappe.new_doc('User')
        user.name = user.email = self.USER
        user.first_name, user.enabled, user.user_type = 'reader', 1, 'System User'
        user.db_insert()
        role = frappe.new_doc('Has Role')
        role.name, role.parent, role.parenttype, role.parentfield, role.idx, role.role = (
            f'{self.USER}-System Manager', self.USER, 'User', 'roles', 1, 'System Manager'
        )
        role.db_insert()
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

    def test_another_companys_invoice_is_refused(self):
        frappe.response['integration_status'] = ''
        with self.assertRaises(frappe.PermissionError):
            siaf_module.get_zatca_integration_status('_ZL Other Company-INV', 'Sales Invoice')
        self.assertEqual(frappe.response['integration_status'], '')

    def test_only_the_three_invoice_doctypes(self):
        with self.assertRaises(frappe.PermissionError):
            siaf_module.get_zatca_integration_status(self.USER, 'User')
