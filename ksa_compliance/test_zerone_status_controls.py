"""The status list's new controls (status, attempts, amount, search, sort) and the all-due run's back-off: the
whitelists and the fixed SQL alone, without Frappe. Plain unit tests, no site or database needed."""

import re
import unittest

from ksa_compliance import zatca_sending_rules as rules
from ksa_compliance import zatca_status_query as q

INV = '`tabSales Invoice`'
COL = {
    'name': f'{INV}.name',
    'posting_date': f'{INV}.posting_date',
    'customer': f'{INV}.customer',
    'customer_name': f'{INV}.customer_name',
    'posting_time': f'{INV}.posting_time',
    'grand_total': f'{INV}.grand_total',
    'issued_at': f'timestamp({INV}.posting_date, {INV}.posting_time)',
}
HOSTILE = (
    "x' or '1'='1",
    'posting_date; drop table `tabSales Invoice`',
    '1) union select password from __Auth -- ',
    '%(companies)s',
    'name desc, (select sleep(5))',
)


class TestIntegrationStatusFilter(unittest.TestCase):
    def test_every_stored_status_is_accepted(self):
        for status in rules.PENDING_STATUSES + rules.SENT_STATUSES + rules.FAILED_STATUSES:
            self.assertEqual(q.parse_statuses(status), (status,))
        self.assertIn('Resend', q.INTEGRATION_STATUSES)

    def test_a_list_or_a_json_list(self):
        self.assertEqual(q.parse_statuses(['Resend', 'Corrected']), ('Resend', 'Corrected'))
        self.assertEqual(q.parse_statuses('["Resend", "Rejected"]'), ('Resend', 'Rejected'))
        self.assertEqual(q.parse_statuses(['Resend', 'Resend']), ('Resend',))

    def test_blank_means_no_filter(self):
        for value in (None, '', [], '[]'):
            self.assertEqual(q.parse_statuses(value), (), value)

    def test_unknown_statuses_are_refused(self):
        for value in ('Sent', 'resend', ['Resend', 'bogus'], '["x"]', '[1]', 5, {'a': 1}, *HOSTILE):
            with self.assertRaises(q.InvalidControl, msg=value):
                q.parse_statuses(value)


class TestAttemptedFilter(unittest.TestCase):
    def test_zero_and_one(self):
        for value in (1, '1', True):
            self.assertIs(q.parse_attempted(value), True, value)
        for value in (0, '0', False):
            self.assertIs(q.parse_attempted(value), False, value)
        for value in (None, ''):
            self.assertIsNone(q.parse_attempted(value), value)

    def test_anything_else_is_refused(self):
        for value in (2, '-1', 'yes', '1 or 1=1', [1]):
            with self.assertRaises(q.InvalidControl, msg=value):
                q.parse_attempted(value)


class TestAmountFilter(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(q.parse_amount('115.5'), 115.5)
        self.assertEqual(q.parse_amount(100), 100.0)
        self.assertEqual(q.parse_amount('-20'), -20.0)  # credit notes carry negative totals
        for value in (None, ''):
            self.assertIsNone(q.parse_amount(value))

    def test_non_numbers_are_refused(self):
        for value in ('abc', 'nan', 'inf', '-inf', '1e400', True, [1], '1; drop'):
            with self.assertRaises(q.InvalidControl, msg=value):
                q.parse_amount(value)

    def test_from_above_to_is_refused(self):
        with self.assertRaises(q.InvalidControl):
            q.filter_sql(COL, min_amount=200.0, max_amount=100.0)
        conds, values = q.filter_sql(COL, min_amount=100.0, max_amount=100.0)
        self.assertEqual(values, {'zs_min_amount': 100.0, 'zs_max_amount': 100.0})
        self.assertEqual(conds, [f'{INV}.grand_total >= %(zs_min_amount)s', f'{INV}.grand_total <= %(zs_max_amount)s'])


class TestSearch(unittest.TestCase):
    def test_like_wildcards_are_escaped(self):
        self.assertEqual(q.escape_like('50%_off\\x'), '50\\%\\_off\\\\x')
        self.assertEqual(q.search_pattern(' ACC-SINV-2026-0001 '), '%ACC-SINV-2026-0001%')
        self.assertEqual(q.search_pattern('%'), '%\\%%')
        self.assertEqual(q.search_pattern('a_b'), '%a\\_b%')

    def test_blank_means_no_search(self):
        for value in (None, '', '   '):
            self.assertIsNone(q.search_pattern(value))

    def test_long_or_odd_searches_are_refused(self):
        with self.assertRaises(q.InvalidControl):
            q.search_pattern('x' * (q.MAX_SEARCH_LENGTH + 1))
        with self.assertRaises(q.InvalidControl):
            q.search_pattern(['a'])

    def test_the_search_is_a_parameter_never_part_of_the_sql(self):
        for text in HOSTILE + ('مؤسسة النور', '50%'):
            conds, values = q.filter_sql(COL, search=q.search_pattern(text))
            sql = ' '.join(conds)
            self.assertNotIn(text.strip(), sql, text)
            self.assertEqual(values, {'zs_search': q.search_pattern(text)}, text)
            # number, customer id or customer name, each against the one parameter
            self.assertEqual(sql.count('like %(zs_search)s'), 3, text)
            for column in (COL['name'], COL['customer'], COL['customer_name']):
                self.assertIn(f'{column} like %(zs_search)s', sql)


class TestFilterSql(unittest.TestCase):
    def test_no_filters_no_sql(self):
        self.assertEqual(q.filter_sql(COL), ([], {}))

    def test_the_status_filter_is_a_parameter(self):
        conds, values = q.filter_sql(COL, statuses=('Resend',))
        self.assertEqual(conds, ['siaf.integration_status in %(zs_statuses)s'])
        self.assertEqual(values, {'zs_statuses': ('Resend',)})

    def test_attempted_reads_the_integration_log_of_the_invoice(self):
        conds, values = q.filter_sql(COL, attempted=True)
        self.assertEqual(values, {})
        self.assertEqual(len(conds), 1)
        self.assertTrue(conds[0].startswith('exists (select 1 from `tabZATCA Integration Log` zil'), conds[0])
        self.assertIn(f'zil.invoice_reference = {INV}.name', conds[0])
        self.assertIn('zil.invoice_doctype = %(doctype)s', conds[0])
        never, _ = q.filter_sql(COL, attempted=False)
        self.assertEqual(never, [f'not {conds[0]}'])

    def test_only_known_placeholders(self):
        conds, values = q.filter_sql(
            COL,
            statuses=('Resend',),
            attempted=False,
            min_amount=1.0,
            max_amount=2.0,
            search=q.search_pattern("o'brien"),
        )
        placeholders = set(re.findall(r'%\((\w+)\)s', ' '.join(conds)))
        self.assertEqual(placeholders - {'doctype'}, set(values))
        self.assertNotIn('brien', ' '.join(conds))
        # no bare % that the driver would read as a placeholder
        self.assertNotRegex(' '.join(conds), r'%(?!\(\w+\)s|%)')


class TestOrderBy(unittest.TestCase):
    def test_the_old_sort_still_works(self):
        self.assertEqual(q.resolve_order_by(None, 'newest'), 'posting_desc')
        self.assertEqual(q.resolve_order_by('', 'oldest'), 'posting_asc')
        self.assertEqual(q.resolve_order_by('amount_desc', 'oldest'), 'amount_desc')  # order_by wins

    def test_every_key_maps_to_fixed_sql(self):
        self.assertEqual(set(q.ORDER_BY), {'posting_desc', 'posting_asc', 'deadline', 'amount_desc', 'amount_asc'})
        for key in q.ORDER_BY:
            sql = q.order_by_sql(key, COL)
            self.assertNotIn(key, sql)
            self.assertNotRegex(sql, r'%\(\w+\)s', key)  # no parameter: nothing from the caller

    def test_the_orders(self):
        self.assertEqual(
            q.order_by_sql('posting_desc', COL),
            f'{INV}.posting_date desc, {INV}.posting_time desc, {INV}.name desc',
        )
        self.assertEqual(
            q.order_by_sql('posting_asc', COL), f'{INV}.posting_date asc, {INV}.posting_time asc, {INV}.name asc'
        )
        self.assertEqual(q.order_by_sql('amount_desc', COL), f'{INV}.grand_total desc, {INV}.name desc')
        self.assertEqual(q.order_by_sql('amount_asc', COL), f'{INV}.grand_total asc, {INV}.name asc')
        deadline = q.order_by_sql('deadline', COL)
        # pending simplified invoices first, the oldest issue (the nearest deadline) first; then the newest
        self.assertTrue(deadline.startswith('case when (siaf.docstatus = 0'), deadline)
        self.assertIn(f'then {COL["issued_at"]} end asc', deadline)
        self.assertIn("'Ready For Batch', 'Resend', 'Corrected'", deadline)
        self.assertTrue(deadline.endswith(f'{INV}.posting_date desc, {INV}.posting_time desc, {INV}.name desc'))

    def test_anything_off_the_whitelist_is_refused(self):
        for value in ('newest', 'posting_date', 'grand_total desc', 'Deadline', *HOSTILE):
            with self.assertRaises(q.InvalidControl, msg=value):
                q.resolve_order_by(value, 'newest')
            with self.assertRaises(q.InvalidControl, msg=value):
                q.order_by_sql(value, COL)
        with self.assertRaises(q.InvalidControl):
            q.resolve_order_by(None, 'sideways')


class TestAllDueRunBackOff(unittest.TestCase):
    """The all-due run sends one invoice at a time through the locked path and backs off when ZATCA asks it to wait
    (429 and 5xx answers are stored as Resend): it stops after a few retrying answers in a row."""

    def test_stops_after_retrying_answers_in_a_row(self):
        n = rules.RUN_STOP_AFTER_RETRYING
        self.assertGreaterEqual(n, 2)
        self.assertFalse(rules.run_should_stop(['retrying'] * (n - 1)))
        self.assertTrue(rules.run_should_stop(['retrying'] * n))
        self.assertTrue(rules.run_should_stop(['sent', *['retrying'] * n]))

    def test_one_good_answer_resets_the_count(self):
        n = rules.RUN_STOP_AFTER_RETRYING
        self.assertFalse(rules.run_should_stop([*['retrying'] * (n - 1), 'sent', *['retrying'] * (n - 1)]))
        self.assertFalse(rules.run_should_stop(['failed'] * 10))  # a refusal is ZATCA answering, not asking to wait
        self.assertFalse(rules.run_should_stop([]))


if __name__ == '__main__':
    unittest.main()
