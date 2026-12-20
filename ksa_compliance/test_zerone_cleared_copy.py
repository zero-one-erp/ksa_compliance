"""ZR-960 on a site: ZATCA's cleared copy of a standard (B2B) invoice is kept once, as received, linked to its record,
and used for the printed QR, the XML download and the PDF/A-3. A Duplicate takes the copy from an earlier answer, else
the record is marked missing. ZATCA itself is never called: its HTTP answer (api.clear_invoice / report_invoice) is
stood in for, and the commit the send path makes is mocked so every test rolls back.

On ZeroneSiteTestCase, not FrappeTestCase: see zerone_test_support.py."""

import base64
import json
import os
import tempfile
from unittest import mock

import frappe
from frappe.utils import now_datetime
from result import Err, Ok

from ksa_compliance import zatca_cleared_copy as cleared_copy
from ksa_compliance import zatca_sending
from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields import (
    sales_invoice_additional_fields as siaf_module,
)
from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields import (
    SalesInvoiceAdditionalFields,
)
from ksa_compliance.patches import _2026_12_20_keep_cleared_copies as backfill
from ksa_compliance.zatca_api import ReportOrClearInvoiceError, ReportOrClearInvoiceResult
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

SIAF = 'Sales Invoice Additional Fields'
LOG = 'ZATCA Integration Log'
COMPANY = '_ZC Company'
CUSTOMER = '_ZC Customer'
INVOICE = '_ZC-INV-1'
RECORD = '_ZC-SIAF-1'
UUID = '3cf5ee18-ee25-44ea-a444-2c37ba7f28be'
SIGNED_QR = 'U0lHTkVELUhFUkU='  # the QR signed here
ZATCA_QR = 'WkFUQ0EtU1RBTVBFRA=='  # the QR in ZATCA's cleared copy


def _xml(uuid=UUID, qr=ZATCA_QR):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
        f'xmlns:cac="{cleared_copy.CAC}" xmlns:cbc="{cleared_copy.CBC}">'
        f'<cbc:ID>{INVOICE}</cbc:ID><cbc:UUID>{uuid}</cbc:UUID>'
        '<cac:AdditionalDocumentReference><cbc:ID>QR</cbc:ID><cac:Attachment>'
        f'<cbc:EmbeddedDocumentBinaryObject mimeCode="text/plain">{qr}</cbc:EmbeddedDocumentBinaryObject>'
        '</cac:Attachment></cac:AdditionalDocumentReference></Invoice>'
    )


def _b64(xml):
    return base64.b64encode(xml.encode('utf-8')).decode()


def _cleared_answer(xml=None):
    return json.dumps({'clearanceStatus': 'CLEARED', 'clearedInvoice': _b64(xml or _xml())})


def _invoice(name=INVOICE):
    doc = frappe.new_doc('Sales Invoice')
    doc.name, doc.company, doc.customer, doc.customer_name = name, COMPANY, CUSTOMER, CUSTOMER
    doc.posting_date, doc.posting_time = now_datetime().date(), now_datetime().time()
    doc.docstatus, doc.grand_total, doc.currency = 1, 115, 'SAR'
    doc.db_insert()


def _siaf(name=RECORD, invoice=INVOICE, status='Ready For Batch', docstatus=0, transaction='0100000', **values):
    doc = frappe.new_doc(SIAF)
    doc.name, doc.sales_invoice, doc.invoice_doctype = name, invoice, 'Sales Invoice'
    doc.integration_status, doc.docstatus, doc.is_latest = status, docstatus, 1
    doc.invoice_type_transaction, doc.uuid, doc.qr_code = transaction, UUID, SIGNED_QR
    doc.update(values)
    doc.db_insert()


def _log(answer, record=RECORD, status='Accepted'):
    frappe.get_doc(
        {
            'doctype': LOG,
            'invoice_doctype': 'Sales Invoice',
            'invoice_reference': INVOICE,
            'invoice_additional_fields_reference': record,
            'zatca_message': answer,
            'status': status,
            'zatca_status': 'CLEARED' if status != 'Duplicate' else '',
            'zatca_http_status_code': 200 if status != 'Duplicate' else 409,
        }
    ).insert(ignore_permissions=True)


class _ClearedCopyTestCase(ZeroneSiteTestCase):
    invoice_type = 'Standard'

    def setUp(self):
        super().setUp()
        for target in ('commit', 'rollback'):
            patcher = mock.patch.object(frappe.db, target)
            patcher.start()
            self.addCleanup(patcher.stop)
        settings = mock.MagicMock(
            security_token='token',
            production_security_token='token',
            fatoora_server_url='https://zatca.invalid',
            company=COMPANY,
        )
        settings.get_password.return_value = 'secret'
        for patcher in (
            mock.patch.object(siaf_module.ZATCABusinessSettings, 'for_invoice', return_value=settings),
            mock.patch.object(SalesInvoiceAdditionalFields, '_get_buyer_doc', return_value=None),
            mock.patch.object(SalesInvoiceAdditionalFields, 'get_signed_xml', return_value='<Invoice/>'),
            mock.patch.object(siaf_module, '_get_invoice_type', return_value=self.invoice_type),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        _invoice()

    def tearDown(self):
        frappe.local.message_log = []
        super().tearDown()

    @staticmethod
    def _answer(code, raw='{}', cleared_invoice=None, endpoint='clear_invoice'):
        """ZATCA's HTTP answer, as zatca_api returns it: Ok below 300, else Err with the raw body."""
        if code >= 300:
            value = Err(ReportOrClearInvoiceError(response=raw, error=''))
        else:
            value = Ok(
                ReportOrClearInvoiceResult(
                    status='CLEARED' if endpoint == 'clear_invoice' else 'REPORTED',
                    invoice_hash=None,
                    cleared_invoice=cleared_invoice,
                    warnings=[],
                    errors=[],
                    raw_response=raw,
                )
            )
        return mock.patch.object(siaf_module.api, endpoint, return_value=(value, code))

    def _send(self, code, **answer):
        with self._answer(code, **answer), mock.patch.object(siaf_module.frappe, 'log_error') as log_error:
            zatca_sending.send_pending(RECORD)
        return frappe.get_doc(SIAF, RECORD), log_error


class TestTheClearedCopyIsKept(_ClearedCopyTestCase):
    def setUp(self):
        super().setUp()
        _siaf()

    def test_an_accepted_clearance_keeps_zatcas_copy_with_its_fingerprint(self):
        doc, log_error = self._send(200, raw=_cleared_answer(), cleared_invoice=_b64(_xml()))
        self.assertEqual((doc.integration_status, doc.docstatus), ('Accepted', 1))
        self.assertEqual(doc.cleared_copy, cleared_copy.KEPT)
        self.assertEqual(doc.cleared_xml, _xml())
        self.assertEqual(doc.cleared_xml_sha256, cleared_copy.fingerprint(_xml()))
        log_error.assert_not_called()

    def test_accepted_with_warnings_is_cleared_too(self):
        doc, _ = self._send(202, raw=_cleared_answer(), cleared_invoice=_b64(_xml()))
        self.assertEqual(doc.integration_status, 'Accepted with warnings')
        self.assertEqual(doc.cleared_copy, cleared_copy.KEPT)

    def test_the_print_the_download_and_the_pdf_use_zatcas_copy(self):
        doc, _ = self._send(200, raw=_cleared_answer(), cleared_invoice=_b64(_xml()))
        self.assertEqual(doc.legal_qr_code, ZATCA_QR)
        self.assertEqual(doc.get_legal_xml(), _xml())
        self.assertIsNotNone(doc.qr_image_src)

        siaf_module.download_xml(RECORD)
        self.assertEqual(frappe.response.filecontent, _xml())
        self.assertEqual(frappe.response.filename, f'{RECORD}-cleared.xml')

        handle, pdf_path = tempfile.mkstemp(suffix='.pdf')
        os.close(handle)
        self.addCleanup(os.remove, pdf_path)
        with (
            mock.patch.object(siaf_module.frappe, 'get_print'),
            mock.patch.object(siaf_module, 'get_file_data_from_writer', return_value=b'%PDF'),
            mock.patch.object(siaf_module, 'convert_to_pdf_a3_b', return_value=pdf_path) as convert,
        ):
            siaf_module.download_zatca_pdf(RECORD)
        self.assertEqual(convert.call_args.args[4], _xml())  # the XML embedded in the PDF/A-3

    def test_the_copy_is_kept_even_when_the_save_after_the_answer_fails(self):
        # The send path commits ZATCA's answer before save() and submit(); the copy goes with it
        with self.assertRaises(RuntimeError), mock.patch.object(
            SalesInvoiceAdditionalFields, 'save', side_effect=RuntimeError('save failed')
        ):
            with self._answer(200, raw=_cleared_answer(), cleared_invoice=_b64(_xml())):
                doc = frappe.get_doc(SIAF, RECORD)
                doc.flags.commit_zatca_answer = True
                doc.submit_to_zatca()
        self.assertEqual(
            frappe.db.get_value(SIAF, RECORD, ['cleared_copy', 'cleared_xml_sha256']),
            (cleared_copy.KEPT, cleared_copy.fingerprint(_xml())),
        )

    def test_a_copy_of_another_invoice_is_never_kept(self):
        other = _xml(uuid='00000000-0000-4000-8000-000000000000')
        doc, log_error = self._send(200, raw=_cleared_answer(other), cleared_invoice=_b64(other))
        self.assertEqual(doc.cleared_copy, cleared_copy.MISSING)
        self.assertFalse(doc.cleared_xml)
        self.assertEqual(doc.legal_qr_code, SIGNED_QR)
        log_error.assert_called_once()
        self.assertEqual(log_error.call_args.kwargs['title'], 'ZATCA Cleared Copy Missing')
        self.assertIn(cleared_copy.OTHER_INVOICE, log_error.call_args.kwargs['message'])
        self.assertEqual(log_error.call_args.kwargs['reference_name'], INVOICE)


class TestADuplicate(_ClearedCopyTestCase):
    """208/409: an earlier send reached ZATCA, usually after its answer was lost."""

    def setUp(self):
        super().setUp()
        _siaf()

    def test_a_duplicate_takes_the_copy_from_an_earlier_answer(self):
        _log(_cleared_answer())
        doc, log_error = self._send(409, raw='{"clearanceStatus": "NOT_CLEARED"}')
        self.assertEqual((doc.integration_status, doc.docstatus), ('Duplicate', 1))
        self.assertEqual(doc.cleared_copy, cleared_copy.KEPT)
        self.assertEqual(doc.cleared_xml, _xml())
        log_error.assert_not_called()

    def test_a_duplicate_answer_that_carries_the_copy_keeps_it(self):
        doc, _ = self._send(409, raw=_cleared_answer())
        self.assertEqual(doc.cleared_copy, cleared_copy.KEPT)

    def test_a_duplicate_with_no_copy_anywhere_is_marked_for_follow_up(self):
        doc, log_error = self._send(409, raw='{"clearanceStatus": "NOT_CLEARED"}')
        self.assertEqual((doc.integration_status, doc.cleared_copy), ('Duplicate', cleared_copy.MISSING))
        self.assertFalse(doc.cleared_xml)
        self.assertEqual(doc.legal_qr_code, SIGNED_QR)  # until the copy is kept
        self.assertEqual(log_error.call_args.kwargs['title'], 'ZATCA Cleared Copy Missing')
        self.assertIn(RECORD, log_error.call_args.kwargs['message'])


class TestNoCopyIsExpected(_ClearedCopyTestCase):
    def test_a_rejected_standard_invoice_has_none(self):
        _siaf()
        doc, log_error = self._send(400, raw='{"clearanceStatus": "NOT_CLEARED"}')
        self.assertEqual(doc.integration_status, 'Rejected')
        self.assertFalse(doc.cleared_copy)
        self.assertFalse(doc.cleared_xml)
        log_error.assert_not_called()


class TestASimplifiedInvoice(_ClearedCopyTestCase):
    invoice_type = 'Simplified'

    def test_a_reported_invoice_has_none_and_prints_its_own_qr(self):
        _siaf(transaction='0200000')
        doc, log_error = self._send(200, raw='{"reportingStatus": "REPORTED"}', endpoint='report_invoice')
        self.assertEqual(doc.integration_status, 'Accepted')
        self.assertFalse(doc.cleared_copy)
        self.assertEqual(doc.legal_qr_code, SIGNED_QR)
        log_error.assert_not_called()


class TestTheCopyNeverChanges(_ClearedCopyTestCase):
    def setUp(self):
        super().setUp()
        _siaf(
            status='Accepted',
            docstatus=1,
            cleared_copy=cleared_copy.KEPT,
            cleared_xml=_xml(),
            cleared_xml_sha256=cleared_copy.fingerprint(_xml()),
        )

    def test_a_save_cannot_replace_or_clear_it(self):
        for change in ({'cleared_xml': _xml(qr='T1RIRVI=')}, {'cleared_xml': None}, {'cleared_copy': ''}):
            doc = frappe.get_doc(SIAF, RECORD)
            doc._doc_before_save = frappe.get_doc(SIAF, RECORD)
            doc.update(change)
            with self.assertRaises(frappe.ValidationError, msg=str(change)):
                doc._refuse_changing_the_cleared_copy()

    def test_a_later_answer_does_not_replace_it(self):
        doc = frappe.get_doc(SIAF, RECORD)
        other = _xml(qr='T1RIRVI=')
        doc._keep_cleared_copy('Accepted', _cleared_answer(other), _b64(other))
        self.assertEqual(doc.cleared_xml, _xml())

    def test_a_copy_changed_in_the_database_is_never_used(self):
        frappe.db.set_value(SIAF, RECORD, 'cleared_xml', _xml(qr='Rk9SR0VE'), update_modified=False)
        doc = frappe.get_doc(SIAF, RECORD)
        self.assertIsNone(doc.get_cleared_xml())
        self.assertIsNone(doc.legal_qr_code)  # the print shows its missing QR, never a QR ZATCA did not stamp
        self.assertIsNone(doc.qr_image_src)
        with self.assertRaises(frappe.ValidationError):
            siaf_module.download_xml(RECORD)


class TestBackfill(_ClearedCopyTestCase):
    def test_cleared_records_take_their_copy_from_their_logs_or_are_marked_missing(self):
        _siaf('_ZC-SIAF-LOGGED', status='Accepted', docstatus=1)
        _log(_cleared_answer(), record='_ZC-SIAF-LOGGED')
        _siaf('_ZC-SIAF-LOST', status='Duplicate', docstatus=1)
        _log('{"clearanceStatus": "NOT_CLEARED"}', record='_ZC-SIAF-LOST', status='Duplicate')
        _siaf('_ZC-SIAF-SIMPLE', status='Accepted', docstatus=1, transaction='0200000')
        _siaf('_ZC-SIAF-REJECTED', status='Rejected', docstatus=1)

        backfill.execute()
        backfill.execute()  # runs again without change

        self.assertEqual(
            frappe.db.get_value(SIAF, '_ZC-SIAF-LOGGED', ['cleared_copy', 'cleared_xml', 'cleared_xml_sha256']),
            (cleared_copy.KEPT, _xml(), cleared_copy.fingerprint(_xml())),
        )
        self.assertEqual(frappe.db.get_value(SIAF, '_ZC-SIAF-LOST', 'cleared_copy'), cleared_copy.MISSING)
        self.assertFalse(frappe.db.get_value(SIAF, '_ZC-SIAF-SIMPLE', 'cleared_copy'))
        self.assertFalse(frappe.db.get_value(SIAF, '_ZC-SIAF-REJECTED', 'cleared_copy'))
