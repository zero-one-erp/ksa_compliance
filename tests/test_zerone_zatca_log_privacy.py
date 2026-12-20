"""ZR-2707: ZATCA's answer is never written to the ksa log. ksa_compliance/zatca_api.py run without a site (its
package's logger stood in for), requests.post answering with a real requests Response. The site test is
ksa_compliance/test_zerone_zatca_log_privacy.py."""

import base64
import importlib.util
import json
import sys
import types
from pathlib import Path
import unittest
from unittest import mock

import requests

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'


def _load_api():
    """zatca_api.py with `from ksa_compliance import logger` answered by a stand-in package, restored after."""
    stand_in = types.ModuleType('ksa_compliance')
    stand_in.logger = mock.MagicMock()
    saved = sys.modules.get('ksa_compliance')
    sys.modules['ksa_compliance'] = stand_in
    try:
        spec = importlib.util.spec_from_file_location('zatca_api_under_test', PACKAGE / 'zatca_api.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        if saved is None:
            sys.modules.pop('ksa_compliance', None)
        else:
            sys.modules['ksa_compliance'] = saved
    return module


api = _load_api()
BUYER = '_ZL buyer street 12'
CLEARED = base64.b64encode(f'<Invoice><Buyer>{BUYER}</Buyer></Invoice>'.encode()).decode()


def _response(status, text):
    response = requests.models.Response()
    response.status_code, response._content = status, text.encode('utf-8')
    response.url, response.reason, response.encoding = 'https://zatca.invalid/x', 'X', 'utf-8'
    return response


class AnswersAreNotLogged(unittest.TestCase):
    def _call(self, response, csid=False):
        with mock.patch.object(api.requests, 'post', return_value=response), mock.patch.object(api, 'logger') as log:
            if csid:
                result, code = api.get_compliance_csid('https://zatca.invalid/', 'csr', 'otp')
            else:
                result, code = api.clear_invoice(
                    'https://zatca.invalid/', '<Invoice/>', 'uuid', 'hash', 'token', 'secret',
                    api.ZatcaSendMode.Production,
                )
        return result, code, '\n'.join(str(call) for call in log.mock_calls)

    def test_a_duplicate_carrying_the_cleared_invoice(self):
        body = json.dumps({'clearanceStatus': 'NOT_CLEARED', 'clearedInvoice': CLEARED})
        result, code, logged = self._call(_response(409, body))
        self.assertEqual(code, 409)
        self.assertNotIn(CLEARED, logged)
        self.assertNotIn('clearedInvoice', logged)
        self.assertIn('HTTP 409', logged)
        self.assertEqual(result.err_value.response, body)  # the caller still keeps it in the integration log

    def test_a_rejection_logs_its_codes_only(self):
        body = json.dumps(
            {
                'validationResults': {'errorMessages': [{'code': 'BR-KSA-08', 'message': 'Seller id missing'}]},
                'clearedInvoice': CLEARED,
            }
        )
        _result, _code, logged = self._call(_response(400, body))
        self.assertIn('BR-KSA-08', logged)
        self.assertNotIn(CLEARED, logged)

    def test_an_ok_answer_that_cannot_be_read(self):
        _result, _code, logged = self._call(_response(200, f'not json {BUYER}'))
        self.assertNotIn(BUYER, logged)

    def test_a_csid_error_that_is_the_answer_itself(self):
        result, _code, logged = self._call(_response(502, f'<html>{BUYER}</html>'), csid=True)
        self.assertIn(BUYER, result.err_value)  # still shown to whoever onboards, as before
        self.assertNotIn(BUYER, logged)

    def test_loggable_error_keeps_short_parsed_messages(self):
        self.assertEqual(api.loggable_error('Invalid OTP', _response(400, '{"errors": ["Invalid OTP"]}')), 'Invalid OTP')
        self.assertEqual(len(api.loggable_error('x' * 5000, None)), api.MAX_LOGGED_ERROR)
        self.assertEqual(api.loggable_response(None), 'none')


if __name__ == '__main__':
    unittest.main()
