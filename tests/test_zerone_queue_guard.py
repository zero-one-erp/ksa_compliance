"""I1 of the PR 7 security review: the button that queues the sending run takes POST only and a ZATCA manager.
Read from the source, no site needed; the site test is ksa_compliance/test_zerone_queue_guard.py."""

import ast
from pathlib import Path
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'


def _function(path, name):
    tree = ast.parse(path.read_text())
    return next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name)


class TestQueueGuard(unittest.TestCase):
    def setUp(self):
        self.fn = _function(PACKAGE / 'background_jobs.py', 'add_batch_to_background_queue')

    def test_it_is_whitelisted_for_post_only(self):
        whitelists = [
            d for d in self.fn.decorator_list if isinstance(d, ast.Call) and ast.unparse(d.func) == 'frappe.whitelist'
        ]
        self.assertEqual(len(whitelists), 1, 'whitelisted once, with arguments')
        methods = {k.arg: ast.literal_eval(k.value) for k in whitelists[0].keywords}.get('methods')
        self.assertEqual(methods, ['POST'])

    def test_the_role_check_comes_first(self):
        first = self.fn.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):  # the docstring
            first = self.fn.body[1]
        self.assertIsInstance(first, ast.Expr)
        self.assertEqual(ast.unparse(first.value), '_check_queue_manager()')

    def test_the_page_calls_it_by_post(self):
        js = (PACKAGE / 'ksa_compliance' / 'page' / 'e_invoicing_sync' / 'e_invoicing_sync.js').read_text()
        start = js.index('add_batch_to_background_queue')
        call = js[js.rindex('frappe.call({', 0, start) : js.index('args:', start)]
        self.assertIn('type: "POST"', call)


if __name__ == '__main__':
    unittest.main()
