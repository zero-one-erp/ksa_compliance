# Copyright (c) 2026, LavaLoon and contributors
# For license information, please see license.txt
from unittest.mock import patch

from frappe.tests.utils import FrappeTestCase
from requests.exceptions import Timeout
from result import is_err

from ksa_compliance.zatca_api import ZATCA_API_TIMEOUT_SECONDS, api_call


class TestZatcaApi(FrappeTestCase):
    def test_post_is_called_with_configured_timeout(self):
        with patch('ksa_compliance.zatca_api.requests.post') as mock_post:
            mock_post.side_effect = Timeout('Connection timed out')
            api_call(
                server='https://example.com/',
                path='invoices/reporting/single',
                headers={},
                body={},
                result_builder=lambda data, raw: data,
                error_builder=lambda response, exception: str(exception),
            )
            self.assertEqual(mock_post.call_args.kwargs.get('timeout'), ZATCA_API_TIMEOUT_SECONDS)

    def test_timeout_produces_err_with_status_code_zero(self):
        with patch('ksa_compliance.zatca_api.requests.post') as mock_post:
            mock_post.side_effect = Timeout('Connection timed out')
            result, status_code = api_call(
                server='https://example.com/',
                path='invoices/reporting/single',
                headers={},
                body={},
                result_builder=lambda data, raw: data,
                error_builder=lambda response, exception: str(exception),
            )
            self.assertTrue(is_err(result))
            self.assertEqual(status_code, 0)

    def test_an_ok_answer_that_cannot_be_read_is_no_answer(self):
        # ZR-469: a 200 whose body is not JSON used to come back with code 200, which stores «Accepted» for an
        # invoice nobody knows ZATCA took. It is code 0 now, so the invoice stays pending (Resend).
        from ksa_compliance import zatca_sending_rules as rules

        for code in (200, 202):
            with patch('ksa_compliance.zatca_api.requests.post') as mock_post:
                response = mock_post.return_value
                response.status_code = code
                response.text = '<html>gateway page</html>'
                response.raise_for_status.return_value = None
                response.json.side_effect = ValueError('not JSON')
                result, status_code = api_call(
                    server='https://example.com/',
                    path='invoices/clearance/single',
                    headers={},
                    body={},
                    result_builder=lambda data, raw: data,
                    error_builder=lambda response, exception: str(exception),
                )
                self.assertTrue(is_err(result), code)
                self.assertEqual(status_code, 0, code)
                self.assertEqual(rules.integration_status_for(status_code), 'Resend', code)

    def test_an_ok_answer_that_reads_keeps_its_code(self):
        with patch('ksa_compliance.zatca_api.requests.post') as mock_post:
            response = mock_post.return_value
            response.status_code = 202
            response.text = '{"status": "REPORTED"}'
            response.raise_for_status.return_value = None
            response.json.return_value = {'status': 'REPORTED'}
            result, status_code = api_call(
                server='https://example.com/',
                path='invoices/reporting/single',
                headers={},
                body={},
                result_builder=lambda data, raw: data,
                error_builder=lambda response, exception: str(exception),
            )
            self.assertFalse(is_err(result))
            self.assertEqual(status_code, 202)
