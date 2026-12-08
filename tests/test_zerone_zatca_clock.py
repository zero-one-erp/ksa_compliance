"""D-20261208-1: every ZATCA time is Saudi time. ksa_compliance/zatca_clock.py run without a site, and the three
writers (the XML's IssueDate/IssueTime, a prepayment reference's, the Phase 1 QR's tag 3) read from the source to
use it. The site test is ksa_compliance/test_zerone_phase1_and_generations.py."""

import ast
import datetime
import importlib.util
from pathlib import Path
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'
_spec = importlib.util.spec_from_file_location('zatca_clock', PACKAGE / 'zatca_clock.py')
clock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(clock)


class SaudiMoment(unittest.TestCase):
    def test_a_riyadh_site_is_written_as_recorded(self):
        self.assertEqual(clock.issue_date_time('2026-12-08', '02:12:05.123456', 'Asia/Riyadh'),
                         ('2026-12-08', '02:12:05'))
        self.assertEqual(clock.qr_timestamp('2026-12-08', '02:12:05', 'Asia/Riyadh'), '2026-12-08T02:12:05')

    def test_the_qr_has_no_z(self):
        # ZATCA's app shows tag 3's clock as written; a «Z» time showed the elet sale (02:12 Riyadh) as 23:12.
        self.assertFalse(clock.qr_timestamp('2026-12-08', '02:12:00', 'Asia/Riyadh').endswith('Z'))

    def test_a_site_left_on_another_zone_still_sends_the_saudi_moment(self):
        # 00:12 in Berlin (CET, UTC+1) is 02:12 in Riyadh; 23:12 UTC on the 7th is 02:12 on the 8th.
        self.assertEqual(clock.issue_date_time('2026-12-08', '00:12:00', 'Europe/Berlin'), ('2026-12-08', '02:12:00'))
        self.assertEqual(clock.issue_date_time('2026-12-07', '23:12:00', 'UTC'), ('2026-12-08', '02:12:00'))
        self.assertEqual(clock.qr_timestamp('2026-12-07', '23:12:00', 'Etc/UTC'), '2026-12-08T02:12:00')
        # Summer time on the other side: 12:00 in Berlin in July (CEST, UTC+2) is 13:00 in Riyadh.
        self.assertEqual(clock.issue_date_time('2026-07-01', '12:00:00', 'Europe/Berlin'), ('2026-07-01', '13:00:00'))
        # Kolkata (UTC+5:30), Frappe's own default for an empty zone: 05:00 is 02:30 in Riyadh.
        self.assertEqual(clock.issue_date_time('2026-12-08', '05:00:00', 'Asia/Kolkata'), ('2026-12-08', '02:30:00'))

    def test_an_empty_zone_is_saudi(self):
        self.assertEqual(clock.issue_date_time('2026-12-08', '02:12:00', None), ('2026-12-08', '02:12:00'))
        self.assertEqual(clock.issue_date_time('2026-12-08', '02:12:00', ''), ('2026-12-08', '02:12:00'))

    def test_frappes_value_shapes(self):
        # MariaDB TIME comes back as a timedelta; single digits must stay two-digit (ZATCA parses hh:mm:ss).
        self.assertEqual(clock.issue_date_time(datetime.date(2026, 1, 2), datetime.timedelta(hours=0, minutes=4,
                                                                                           seconds=5), 'Asia/Riyadh'),
                         ('2026-01-02', '00:04:05'))
        self.assertEqual(clock.issue_date_time('2026-01-02', '0:4:5', 'Asia/Riyadh'), ('2026-01-02', '00:04:05'))
        self.assertEqual(clock.issue_date_time('2026-01-02', datetime.time(9, 8, 7, 999), 'Asia/Riyadh'),
                         ('2026-01-02', '09:08:07'))
        self.assertEqual(clock.issue_date_time('2026-01-02', None, 'Asia/Riyadh'), ('2026-01-02', '00:00:00'))

    def test_an_unknown_zone_refuses(self):
        with self.assertRaises(Exception):
            clock.issue_date_time('2026-12-08', '02:12:00', 'Mars/Olympus')


def _function(path, name):
    tree = ast.parse(path.read_text())
    return next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name)


class TheWritersUseIt(unittest.TestCase):
    def test_the_xml_issue_date_and_time(self):
        path = PACKAGE / 'output_models' / 'e_invoice_output_model.py'
        details = ast.unparse(_function(path, 'get_e_invoice_details'))
        self.assertIn('self.set_issue_date_time()', details)
        self.assertNotIn("xml_name='issue_time'", details)
        self.assertNotIn("xml_name='issue_date'", details)
        self.assertIn('zatca_clock.issue_date_time(', ast.unparse(_function(path, 'set_issue_date_time')))

    def test_a_prepayment_reference(self):
        source = ast.unparse(_function(PACKAGE / 'output_models' / 'prepayment_invoice' / 'invoice_line_factory.py',
                                       '_create_invoice_line'))
        self.assertIn('zatca_clock.issue_date_time(', source)

    def test_the_phase1_qr(self):
        fn = _function(PACKAGE / 'jinja.py', '_format_date')
        body = fn.body[1:] if isinstance(fn.body[0], ast.Expr) and isinstance(fn.body[0].value, ast.Constant) else fn.body
        code = '\n'.join(ast.unparse(node) for node in body)
        self.assertIn('zatca_clock.qr_timestamp(', code)
        self.assertNotIn('utc', code.lower())
        self.assertNotIn('Z', code.replace('zatca_clock', ''))


if __name__ == '__main__':
    unittest.main()
