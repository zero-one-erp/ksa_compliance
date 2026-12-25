"""ZR-2713, ZR-2714, ZR-2715: what logs may hold. ksa_compliance/log_safety.py run without a site, and every log call
of every file of the package read from the source (logger.*, frappe.logger(...).*, log_error however imported, print):
an invoice XML or a raw answer reaches one only through a summary, and a tool's output only through a summary or a cap.
A tripwire, not a proof: a body passed through another function's result is not followed. The site test is
ksa_compliance/test_zerone_zatca_log_privacy.py."""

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


# One list for the whole package. A body is read as a bare name or as the last part of an attribute (self.invoice_xml,
# e.response.text, result.msg); a name assigned from a body, in the same function, is one too.
DOCUMENT_BODIES = {
    'invoice_xml',
    'cleared_xml',
    'signed_xml',
    'xml',
    'xml_content',
    'cleared_invoice',
    'zatca_message',
    'details',
    'credit_note_details',
    'debit_note_details',
    'error',  # zatca_api's ReportOrClearInvoiceError carries the answer
    'text',  # a response's text
    'content',  # a response's bytes
}
TOOL_OUTPUT = {'msg', 'stdout', 'stderr'}
# What may carry a body into a log: a summary takes any body; a cap only a tool's output, never an XML or an answer
SUMMARIES = {'text_summary', 'answer_summary', 'loggable_error', 'loggable_response', '_answer_for_log'}
CAPS = {'capped'}
# Calls whose result is their argument's text, so a name assigned from them holds the body too
PASS_THROUGH = {'str', 'repr', 'format', 'join', 'strip', 'decode', 'encode', 'dumps', 'b64decode', 'b64encode'}
LOG_METHODS = {'debug', 'info', 'warning', 'warn', 'error', 'exception', 'critical', 'log'}


def _called(node):
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', '')


def _is_log_call(node):
    """logger.*, frappe.logger(...).*, frappe.log_error, a bare log_error (however imported), print."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id in ('log_error', 'print')
    if not isinstance(func, ast.Attribute):
        return False
    owner = func.value
    if func.attr == 'log_error':
        return True
    if func.attr not in LOG_METHODS:
        return False
    if isinstance(owner, ast.Name):
        return owner.id.lower().endswith('logger')
    if isinstance(owner, ast.Attribute):
        return owner.attr.lower().endswith('logger')
    return isinstance(owner, ast.Call) and _called(owner) == 'logger'


def _body_reads(node, bodies, tool=frozenset(TOOL_OUTPUT), allowed=frozenset(), assigned=False):
    """The bodies read in an expression outside what its guards allow (tool: the bodies a cap lets through). Of an
    attribute, its last part is what is read (validation_result.details.errors reads errors). For an assignment
    (assigned), only calls that pass their text on carry a body into the name."""
    if isinstance(node, ast.Call):
        name = _called(node)
        if name in SUMMARIES or (assigned and name not in PASS_THROUGH):
            return []
        inner = allowed | tool if name in CAPS else allowed
        func = node.func.value if isinstance(node.func, ast.Attribute) else node.func
        parts = [func, *node.args, *(keyword.value for keyword in node.keywords)]
        return [read for part in parts for read in _body_reads(part, bodies, tool, inner, assigned)]
    if isinstance(node, ast.Name):
        return [node.id] if node.id in bodies and node.id not in allowed else []
    if isinstance(node, ast.Attribute):
        return [ast.unparse(node)] if node.attr in bodies and node.attr not in allowed else []
    return [
        read for child in ast.iter_child_nodes(node) for read in _body_reads(child, bodies, tool, allowed, assigned)
    ]


def _assigned(scope):
    for node in ast.walk(scope):
        if isinstance(node, ast.Assign):
            for target in node.targets:  # names only: self.x = ... does not make self a body
                if isinstance(target, (ast.Tuple, ast.List)) and isinstance(node.value, ast.Call):
                    continue  # a call that passes a text on returns that one text, not a tuple
                for name in target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]:
                    if isinstance(name, ast.Name):
                        yield name.id, node.value
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value is not None:
            if isinstance(node.target, ast.Name):
                yield node.target.id, node.value


def _bodies_in(scope):
    """The shared list, plus the names this scope assigns from a body (until nothing new is found)."""
    bodies = DOCUMENT_BODIES | TOOL_OUTPUT
    tool = set(TOOL_OUTPUT)
    while True:
        grown = set()
        for name, value in _assigned(scope):
            reads = _body_reads(value, bodies, frozenset(tool), assigned=True)
            if reads and name not in bodies:
                grown.add(name)
                if all(read.rsplit('.', 1)[-1] in tool for read in reads):
                    tool.add(name)
        if not grown:
            return bodies, tool
        bodies |= grown


def leaks(source, filename='<source>'):
    """Every (line, body) a log call writes without a summary, or a cap for a tool's output."""
    tree = ast.parse(source, filename)
    found = set()
    scopes = [tree, *(node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))]
    for scope in scopes:
        bodies, tool = _bodies_in(scope)
        for node in ast.walk(scope):
            if isinstance(node, ast.Call) and _is_log_call(node):
                arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
                for argument in arguments:
                    found.update((node.lineno, read) for read in _body_reads(argument, bodies, frozenset(tool)))
    return sorted(found)


def _package_files():
    for path in sorted(PACKAGE.rglob('*.py')):
        if path.name.startswith('test_') or path.name == 'zerone_test_support.py':
            continue
        yield path


class TheGuardItself(unittest.TestCase):
    """Review r3: what the guard must catch, so a green run means something."""

    def test_it_catches_every_form_of_a_body_reaching_a_log(self):
        caught = {
            'logger.info(self.invoice_xml)': 'self.invoice_xml',
            'logger.error(f"answer {doc.zatca_message}")': 'doc.zatca_message',
            'frappe.log_error(message=siaf.cleared_xml)': 'siaf.cleared_xml',
            'log_error("t", e.response.text)': 'e.response.text',
            'print(response.content)': 'response.content',
            'frappe.logger("ksa").info(xml)': 'xml',
            'self.logger.warning(error)': 'error',
            'logger.info(capped(invoice_xml))': 'invoice_xml',
            'logger.info(capped(self.zatca_message))': 'self.zatca_message',
        }
        for line, read in caught.items():
            with self.subTest(line=line):
                self.assertEqual([found for _line, found in leaks(line)], [read])

    def test_it_follows_a_body_through_a_name(self):
        source = 'def f(invoice_xml):\n    message = "x" + invoice_xml\n    frappe.log_error(message=message)\n'
        self.assertEqual(leaks(source), [(3, 'message')])
        tool = 'def f(proc):\n    out = str(proc.stdout)\n    logger.info(capped(out))\n    logger.info(out)\n'
        self.assertEqual(leaks(tool), [(4, 'out')])

    def test_it_lets_summaries_and_capped_tool_output_through(self):
        for line in (
            'logger.info(text_summary(self.invoice_xml))',
            'frappe.log_error(message=log_safety.answer_summary(zatca_message))',
            'logger.info(log_safety.capped(result.msg))',
            'logger.info(capped(proc.stdout))',
            'logger.info(f"Sent {doc.name}")',
            'logger.info(validation_result.details.errors)',  # the last part is what is read
            'xml, reason = check(cleared_invoice)\nlogger.info(reason)',  # a checker's verdict, not the text
        ):
            with self.subTest(line=line):
                self.assertEqual(leaks(line), [])


class NoBodyReachesALog(unittest.TestCase):
    maxDiff = None
    def test_no_file_of_the_package_writes_a_body_to_a_log(self):
        found = {}
        for path in _package_files():
            hits = leaks(path.read_text(encoding='utf-8'), str(path))
            if hits:
                found[str(path.relative_to(PACKAGE))] = hits
        self.assertEqual(found, {})


if __name__ == '__main__':
    unittest.main()
