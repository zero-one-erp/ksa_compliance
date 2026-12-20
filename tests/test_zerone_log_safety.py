"""ZR-2713, ZR-2714, ZR-2715: what logs may hold. ksa_compliance/log_safety.py run without a site, and every log call
of the files that wrote a body read from the source: an invoice XML, a raw answer or a tool's output reaches a log call
only through a summary or a cap. The site test is ksa_compliance/test_zerone_zatca_log_privacy.py."""

import ast
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'
_spec = importlib.util.spec_from_file_location('log_safety', PACKAGE / 'log_safety.py')
log_safety = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(log_safety)

BUYER = '_ZL buyer street 12'
CLEARED = base64.b64encode(f'<Invoice><Buyer>{BUYER}</Buyer></Invoice>'.encode()).decode()


class Summaries(unittest.TestCase):
    def test_a_text_is_its_size_and_hash(self):
        xml = f'<Invoice>{BUYER}</Invoice>'
        summary = log_safety.text_summary(xml)
        self.assertNotIn(BUYER, summary)
        self.assertIn(hashlib.sha256(xml.encode()).hexdigest(), summary)
        self.assertIn(f'{len(xml)} characters', summary)
        self.assertEqual(log_safety.text_summary(None), '0 characters')
        self.assertIn('SHA-256', log_safety.text_summary(xml.encode()))

    def test_an_answer_keeps_its_status_and_codes_never_its_invoice(self):
        answer = json.dumps(
            {
                'clearanceStatus': 'NOT_CLEARED',
                'clearedInvoice': CLEARED,
                'validationResults': {
                    'status': 'ERROR',
                    'errorMessages': [{'code': 'BR-KSA-08', 'message': 'Seller id missing'}],
                    'warningMessages': [{'code': 'BR-KSA-F-06', 'message': 'Rounding'}],
                },
            }
        )
        summary = log_safety.answer_summary(answer)
        self.assertNotIn(CLEARED, summary)
        self.assertNotIn('clearedInvoice', summary)
        for kept in ('NOT_CLEARED', 'BR-KSA-08: Seller id missing', 'BR-KSA-F-06: Rounding', 'SHA-256'):
            self.assertIn(kept, summary)

    def test_an_answer_that_is_not_json_is_its_size_and_hash_only(self):
        for answer in (f'<html>{BUYER}</html>', '[1, 2]', '', None):
            self.assertNotIn(BUYER, log_safety.answer_summary(answer))
        self.assertIn('REPORTED', log_safety.answer_summary('{"reportingStatus": "REPORTED", "errors": ["x"]}'))

    def test_long_output_is_capped(self):
        self.assertEqual(log_safety.capped('short'), 'short')
        long = 'x' * 5000
        capped = log_safety.capped(long)
        self.assertLess(len(capped), 2100)
        self.assertIn('3000 more characters not logged', capped)
        self.assertEqual(log_safety.capped(None), '')


GUARDS = {'text_summary', 'answer_summary', 'capped', 'loggable_error', 'loggable_response', '_answer_for_log'}


def _is_log_call(node):
    func = node.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return (func.value.id == 'logger') or (func.value.id == 'frappe' and func.attr == 'log_error')
    return False


def _raw_reads(node, raw, guarded=False):
    """The raw values read in a log call's arguments outside a guard (a summary or a cap)."""
    found = []
    if isinstance(node, ast.Call):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
        guarded = guarded or name in GUARDS
    if not guarded:
        if isinstance(node, ast.Name) and node.id in raw:
            found.append(node.id)
        if isinstance(node, ast.Attribute) and ast.unparse(node) in raw:
            found.append(ast.unparse(node))
    for child in ast.iter_child_nodes(node):
        found += _raw_reads(child, raw, guarded)
    return found


class NoBodyReachesALog(unittest.TestCase):
    CASES = {
        # file: what it holds that is a body (an XML, a raw answer, a tool's output)
        'ksa_compliance/doctype/sales_invoice_additional_fields/sales_invoice_additional_fields.py': {
            'invoice_xml',
            'zatca_message',
        },
        'compliance_checks.py': {'details', 'credit_note_details', 'debit_note_details', 'zatca_message'},
        'customer_feedback.py': {'e.response.text', 'response.text'},
        'zatca_cli.py': {'result.msg', 'proc.stdout'},
        'zatca_api.py': {'e.response.text', 'response.text', 'error'},
    }

    def test_every_log_call_summarises_or_caps_what_it_writes(self):
        for relative, raw in self.CASES.items():
            tree = ast.parse((PACKAGE / relative).read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and _is_log_call(node):
                    arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
                    reads = [read for argument in arguments for read in _raw_reads(argument, raw)]
                    with self.subTest(file=relative, line=node.lineno):
                        self.assertEqual(reads, [])


if __name__ == '__main__':
    unittest.main()
