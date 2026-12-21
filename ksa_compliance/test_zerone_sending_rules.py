"""The ZATCA sending rules: which mode sends what, and when. Plain unit tests, no site or database needed."""

import ast
import csv
import datetime
import json
import os
import unittest

from ksa_compliance import zatca_sending_rules as rules

D = datetime.datetime


class TestSendingModes(unittest.TestCase):
    def test_legacy_and_unknown_values_mean_hourly_batches(self):
        for value in ('Batches', 'batches', '', None, 'something else'):
            self.assertEqual(rules.normalize_mode(value), rules.MODE_BATCHES, value)
        self.assertEqual(rules.normalize_mode('live'), rules.MODE_LIVE)
        self.assertEqual(rules.normalize_mode('At a set time'), rules.MODE_AT_SET_TIME)
        self.assertEqual(rules.normalize_mode('Every 24 hours'), rules.MODE_EVERY_24_HOURS)

    def test_the_invoice_type_transaction_tells_standard_from_simplified(self):
        self.assertTrue(rules.is_standard_transaction('0100000'))
        self.assertTrue(rules.is_standard_transaction('0100100'))  # export
        self.assertFalse(rules.is_standard_transaction('0200000'))
        self.assertFalse(rules.is_standard_transaction(None))  # precomputed: follows its EGS

    def test_a_standard_invoice_is_sent_on_submit_in_every_mode(self):
        for mode in rules.SENDING_MODES:
            self.assertTrue(rules.send_on_submit(mode, is_standard=True), mode)

    def test_a_simplified_invoice_is_sent_on_submit_only_when_live(self):
        self.assertTrue(rules.send_on_submit('Live', is_standard=False))
        for mode in ('Batches', 'At a set time', 'Every 24 hours', None):
            self.assertFalse(rules.send_on_submit(mode, is_standard=False), mode)

    def test_a_pause_holds_a_simplified_invoice_on_submit_even_when_live(self):
        # D-20261124-218: «Pause holds them too»; a standard invoice is still cleared when issued
        for mode in rules.SENDING_MODES:
            self.assertFalse(rules.send_on_submit(mode, is_standard=False, paused=True), mode)
            self.assertTrue(rules.send_on_submit(mode, is_standard=True, paused=True), mode)
        self.assertTrue(rules.send_on_submit('Live', is_standard=False, paused=False))

    def test_the_hourly_job_keeps_sending_what_it_sent_before(self):
        for mode in ('Live', 'Batches', None):
            for status in rules.PENDING_STATUSES:
                self.assertTrue(rules.hourly_job_sends(mode, False, status), (mode, status))
                self.assertTrue(rules.hourly_job_sends(mode, True, status), (mode, status))

    def test_under_a_scheduled_mode_the_hourly_job_leaves_new_simplified_invoices_to_the_schedule(self):
        for mode in rules.SCHEDULED_MODES:
            self.assertFalse(rules.hourly_job_sends(mode, False, 'Ready For Batch'), mode)
            # retries of attempted ones go on hourly
            self.assertTrue(rules.hourly_job_sends(mode, False, 'Resend'), mode)
            self.assertTrue(rules.hourly_job_sends(mode, False, 'Corrected'), mode)
            # standard invoices never wait
            self.assertTrue(rules.hourly_job_sends(mode, True, 'Ready For Batch'), mode)
            # and nothing waits past the alert threshold
            self.assertTrue(rules.hourly_job_sends(mode, False, 'Ready For Batch', near_reporting_limit=True), mode)


class TestScheduledRuns(unittest.TestCase):
    T = datetime.time(21, 30)

    def test_at_a_set_time_runs_once_a_day_after_the_time(self):
        due = rules.is_scheduled_run_due
        self.assertFalse(due('At a set time', D(2026, 11, 27, 21, 29), self.T, D(2026, 11, 26, 21, 30)))
        self.assertTrue(due('At a set time', D(2026, 11, 27, 21, 30), self.T, D(2026, 11, 26, 21, 30)))
        self.assertTrue(due('At a set time', D(2026, 11, 27, 23, 0), self.T, D(2026, 11, 26, 21, 35)))
        # already ran today
        self.assertFalse(due('At a set time', D(2026, 11, 27, 21, 40), self.T, D(2026, 11, 27, 21, 35)))
        # never ran: runs once the time has come
        self.assertTrue(due('At a set time', D(2026, 11, 27, 22, 0), self.T, None))
        self.assertFalse(due('At a set time', D(2026, 11, 27, 8, 0), self.T, None))
        # no time set: never
        self.assertFalse(due('At a set time', D(2026, 11, 27, 22, 0), None, None))

    def _runs_over_days(self, at, days=3):
        """The runs a dispatcher checking every 5 minutes starts over `days` days, the first run already made."""
        step = datetime.timedelta(minutes=5)
        now, end = D(2026, 11, 25, 0, 0), D(2026, 11, 25, 0, 0) + datetime.timedelta(days=days)
        last, runs = D(2026, 11, 24, 23, 59), []
        while now <= end:
            if rules.is_scheduled_run_due('At a set time', now, at, last):
                last = now
                runs.append(now)
            now += step
        return runs

    def test_a_time_after_the_last_check_of_the_day_still_runs_once_a_day(self):
        # Checks fall at 23:50, 23:55 and 00:00: a set time after 23:55 is caught at 00:00 the next day
        for minute in (50, 56, 57, 59):
            runs = self._runs_over_days(datetime.time(23, minute))
            self.assertEqual(len(runs), 3, (minute, runs))
        self.assertEqual(
            self._runs_over_days(datetime.time(23, 57)),
            [D(2026, 11, 26, 0, 0), D(2026, 11, 27, 0, 0), D(2026, 11, 28, 0, 0)],
        )

    def test_a_late_time_is_due_at_the_first_check_after_it(self):
        due = rules.is_scheduled_run_due
        at = datetime.time(23, 57)
        ran = D(2026, 11, 27, 0, 0)  # the run for 26 Nov 23:57
        self.assertFalse(due('At a set time', D(2026, 11, 27, 23, 55), at, ran))
        self.assertTrue(due('At a set time', D(2026, 11, 28, 0, 0), at, ran))
        # never ran: the first check after the time starts it
        self.assertFalse(due('At a set time', D(2026, 11, 27, 23, 55), at, None))
        self.assertTrue(due('At a set time', D(2026, 11, 28, 0, 0), at, None))

    def test_a_missed_run_is_made_up_once(self):
        due = rules.is_scheduled_run_due
        # the dispatcher was down at 21:30 yesterday and today: it runs at the next check, once
        self.assertTrue(due('At a set time', D(2026, 11, 27, 9, 0), self.T, D(2026, 11, 25, 21, 30)))
        self.assertFalse(due('At a set time', D(2026, 11, 27, 9, 5), self.T, D(2026, 11, 27, 9, 0)))
        self.assertTrue(due('At a set time', D(2026, 11, 27, 21, 30), self.T, D(2026, 11, 27, 9, 0)))

    def test_latest_occurrence(self):
        at = datetime.time(23, 59)
        self.assertEqual(rules.latest_occurrence(D(2026, 11, 28, 0, 0), at), D(2026, 11, 27, 23, 59))
        self.assertEqual(rules.latest_occurrence(D(2026, 11, 27, 23, 59), at), D(2026, 11, 27, 23, 59))

    def test_every_24_hours_runs_a_day_after_the_previous_run(self):
        due = rules.is_scheduled_run_due
        last = D(2026, 11, 26, 10, 0)
        self.assertFalse(due('Every 24 hours', D(2026, 11, 27, 9, 59), None, last))
        self.assertTrue(due('Every 24 hours', D(2026, 11, 27, 10, 0), None, last))
        self.assertTrue(due('Every 24 hours', D(2026, 11, 27, 10, 0), None, None))

    def test_live_and_batches_have_no_scheduled_run(self):
        for mode in ('Live', 'Batches', None):
            self.assertFalse(rules.is_scheduled_run_due(mode, D(2026, 11, 27, 23, 0), self.T, None), mode)


class TestStatusGroups(unittest.TestCase):
    def test_groups(self):
        self.assertEqual(rules.status_group('Accepted'), 'sent')
        self.assertEqual(rules.status_group('Accepted with warnings'), 'sent')
        for status in ('Ready For Batch', 'Resend', 'Corrected', '', None):
            self.assertEqual(rules.status_group(status), 'not_sent', status)
        self.assertEqual(rules.status_group(None, has_additional_fields=False), 'not_sent')
        for status in ('Rejected', 'Clearance switched off'):
            self.assertEqual(rules.status_group(status), 'failed', status)
        # 208/409: ZATCA already holds the invoice
        self.assertEqual(rules.status_group('Duplicate'), 'sent')

    def test_statuses_for_group_cover_every_status(self):
        every = set(rules.PENDING_STATUSES + rules.SENT_STATUSES + rules.FAILED_STATUSES)
        for status in every:
            self.assertIn(status, rules.statuses_for_group(rules.status_group(status)))
        with self.assertRaises(ValueError):
            rules.statuses_for_group('bogus')


class TestReportingLimitAlert(unittest.TestCase):
    NOW = D(2026, 11, 27, 12, 0)

    def test_alert_threshold_is_20_hours_after_issue(self):
        near = rules.is_near_reporting_limit
        self.assertFalse(near(D(2026, 11, 26, 16, 1), self.NOW))  # 19h59m
        self.assertTrue(near(D(2026, 11, 26, 16, 0), self.NOW))  # exactly 20h
        self.assertTrue(near(D(2026, 11, 25, 12, 0), self.NOW))  # past the limit
        self.assertFalse(near(None, self.NOW))
        self.assertEqual(rules.alert_cutoff(self.NOW), D(2026, 11, 26, 16, 0))

    def test_under_a_scheduled_mode_the_alert_comes_after_the_safety_net(self):
        for mode in rules.SCHEDULED_MODES:
            self.assertEqual(rules.alert_after_hours(mode), 22, mode)
            self.assertGreater(rules.alert_after_hours(mode), rules.ALERT_AFTER_HOURS, mode)
            # the hourly job's safety net still sends at 20 h
            issued = self.NOW - datetime.timedelta(hours=20)
            self.assertTrue(
                rules.hourly_job_sends(mode, False, 'Ready For Batch', rules.is_near_reporting_limit(issued, self.NOW))
            )
            self.assertFalse(rules.is_near_reporting_limit(issued, self.NOW, rules.alert_after_hours(mode)))
        for mode in ('Live', 'Batches', None):
            self.assertEqual(rules.alert_after_hours(mode), 20, mode)

    def test_hours_left(self):
        self.assertEqual(rules.hours_left(D(2026, 11, 26, 16, 0), self.NOW), 4.0)
        self.assertEqual(rules.hours_left(D(2026, 11, 26, 10, 0), self.NOW), -2.0)


class TestSendOutcome(unittest.TestCase):
    """A send's outcome follows the status it stored, not the Ok the submit path answers for every ZATCA reply."""

    def test_only_accepted_statuses_count_as_sent(self):
        for status in rules.SENT_STATUSES:
            self.assertEqual(rules.send_outcome(status), 'sent', status)

    def test_final_refusals_are_failed(self):
        for status in ('Rejected', 'Clearance switched off'):
            self.assertEqual(rules.send_outcome(status), 'failed', status)

    def test_a_duplicate_is_already_at_zatca(self):
        # A retry after a lost answer gets 208/409: the invoice is at ZATCA, not refused
        self.assertEqual(rules.send_outcome('Duplicate'), 'sent')
        self.assertIn('Duplicate', rules.statuses_for_group('sent'))
        self.assertNotIn('Duplicate', rules.statuses_for_group('failed'))

    def test_still_pending_is_retrying(self):
        for status in (*rules.PENDING_STATUSES, '', None):
            self.assertEqual(rules.send_outcome(status), 'retrying', status)


class TestPauseReachesEverySendOnSubmit(unittest.TestCase):
    """D-20261124-218: every place that sends on submit hands the company's pause to send_on_submit, so a paused
    company sends nothing simplified on submit (sales invoice, prepayment, fix rejection)."""

    HERE = os.path.dirname(os.path.abspath(__file__))
    CALLERS = (
        ('standard_doctypes', 'sales_invoice.py'),
        ('standard_doctypes', 'payment_entry', 'payment_entry.py'),
        ('ksa_compliance', 'doctype', 'sales_invoice_additional_fields', 'sales_invoice_additional_fields.py'),
    )

    def _calls(self, *parts):
        with open(os.path.join(self.HERE, *parts), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        return [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'send_on_submit'
        ]

    def test_each_caller_passes_the_pause(self):
        for parts in self.CALLERS:
            calls = self._calls(*parts)
            self.assertEqual(len(calls), 1, parts[-1])
            keywords = {k.arg for k in calls[0].keywords}
            self.assertIn('paused', keywords, parts[-1])

    def test_the_pause_field_is_read_only(self):
        # L1: only set_sending_paused (ZATCA manager check, audit comment) changes it, never the form or set_value
        path = os.path.join(
            self.HERE, 'ksa_compliance', 'doctype', 'zatca_business_settings', 'zatca_business_settings.json'
        )
        with open(path, encoding='utf-8') as f:
            fields = {d['fieldname']: d for d in json.load(f)['fields']}
        self.assertEqual(fields['sending_paused'].get('read_only'), 1)


class TestZatcaAnswers(unittest.TestCase):
    """ZATCA's HTTP answer and the status it leaves (ZR-468): a refused certificate or secret is not a rejection."""

    def test_a_refused_certificate_or_secret_stays_pending(self):
        for code in (401, 403):
            status = rules.integration_status_for(code)
            self.assertEqual(status, 'Resend', code)
            self.assertIn(status, rules.PENDING_STATUSES)
            self.assertEqual(rules.send_outcome(status), 'retrying', code)
            self.assertEqual(rules.status_group(status), 'not_sent', code)
            self.assertTrue(rules.is_auth_failure(code))

    def test_a_refused_invoice_is_still_final(self):
        self.assertEqual(rules.integration_status_for(400), 'Rejected')
        self.assertEqual(rules.send_outcome('Rejected'), 'failed')
        self.assertFalse(rules.is_auth_failure(400))

    def test_the_other_answers_keep_their_status(self):
        cases = {
            200: 'Accepted',
            201: 'Accepted',
            202: 'Accepted with warnings',
            208: 'Duplicate',
            303: 'Clearance switched off',
            409: 'Duplicate',
            413: 'Resend',
            418: 'Resend',
            429: 'Resend',
            500: 'Resend',
            503: 'Resend',
            504: 'Resend',
            0: 'Resend',
            None: 'Resend',
        }
        for code, status in cases.items():
            self.assertEqual(rules.integration_status_for(code), status, code)

    def test_a_refused_certificate_is_logged_under_its_own_title(self):
        for code in (401, 403):
            title, message = rules.resend_log(code, 'ACC-SINV-1', 'SIAF-1')
            self.assertEqual(title, rules.AUTH_FAILURE_LOG_TITLE)
            for text in (f'HTTP {code}', 'ACC-SINV-1', 'SIAF-1', 'certificate', 'secret'):
                self.assertIn(text, message)
        for code in (500, 429, 0, None):
            title, message = rules.resend_log(code, 'ACC-SINV-1', 'SIAF-1')
            self.assertEqual(title, rules.RESEND_LOG_TITLE, code)
            self.assertNotIn('certificate', message)
        self.assertNotEqual(rules.AUTH_FAILURE_LOG_TITLE, rules.RESEND_LOG_TITLE)


class TestTransactionFromXml(unittest.TestCase):
    """Device-computed invoices carry their type only in the signed XML (BR-KSA-06, InvoiceTypeCode/@name)."""

    def test_reads_the_name_of_invoice_type_code(self):
        xml = '<Invoice><cbc:ID>1</cbc:ID><cbc:InvoiceTypeCode name="0100000">388</cbc:InvoiceTypeCode></Invoice>'
        self.assertEqual(rules.transaction_from_xml(xml), '0100000')
        self.assertTrue(rules.is_standard_transaction(rules.transaction_from_xml(xml)))
        single = "<InvoiceTypeCode listID='x' name='0200100'>381</InvoiceTypeCode>"
        self.assertEqual(rules.transaction_from_xml(single), '0200100')

    def test_none_without_a_type(self):
        for xml in (None, '', '<Invoice/>', '<cbc:InvoiceTypeCode>388</cbc:InvoiceTypeCode>'):
            self.assertIsNone(rules.transaction_from_xml(xml), xml)


class TestRefusedCredentialsBackOff(unittest.TestCase):
    """ZR-963: after ZATCA refuses a sender's certificate or secret, the automatic runs wait 1, 2, 4, 8, 16 hours,
    then a day, before trying it again; any answer about an invoice itself ends the wait."""

    NOW = D(2026, 12, 20, 10, 0)

    def test_the_wait_doubles_up_to_a_day(self):
        hours = [rules.auth_backoff(n).total_seconds() / 3600 for n in range(0, 9)]
        self.assertEqual(hours, [0, 1, 2, 4, 8, 16, 24, 24, 24])

    def test_each_refusal_in_a_row_adds_one_once_the_wait_has_ended(self):
        state, at = None, self.NOW
        for refusals, code in enumerate((401, 403, 401), start=1):
            state = rules.next_backoff(state, code, at)
            self.assertEqual(state['refusals'], refusals)
            self.assertEqual(state['until'], (at + rules.auth_backoff(refusals)).isoformat())
            at = datetime.datetime.fromisoformat(state['until'])  # the try of the next run

    def test_refusals_during_the_wait_do_not_add(self):
        # review N1: six sales in a minute (each sent at submission) must not make it a day's wait
        state = rules.next_backoff(None, 401, self.NOW)
        for minutes in range(1, 7):
            later = rules.next_backoff(state, 401, self.NOW + datetime.timedelta(minutes=minutes))
            self.assertEqual(later, state, minutes)
        # the next hourly run, up to BACKOFF_SLACK early, is the try that counts
        self.assertEqual(rules.next_backoff(state, 403, D(2026, 12, 20, 10, 58))['refusals'], 2)

    def test_any_other_answer_ends_it_and_no_answer_changes_nothing(self):
        refused = rules.next_backoff(None, 401, self.NOW)
        for code in (200, 202, 208, 303, 400, 409, 429, 500, 503):
            self.assertIsNone(rules.next_backoff(refused, code, self.NOW), code)
        for code in (0, None):
            self.assertEqual(rules.next_backoff(refused, code, self.NOW), refused, code)
            self.assertIsNone(rules.next_backoff(None, code, self.NOW), code)

    def test_it_holds_until_a_little_before_its_end(self):
        state = rules.next_backoff(None, 401, self.NOW)  # until 11:00
        self.assertTrue(rules.backoff_holds(state, self.NOW))
        self.assertTrue(rules.backoff_holds(state, D(2026, 12, 20, 10, 54)))
        # the next hourly run may start a minute or two early; it is that run's try
        self.assertFalse(rules.backoff_holds(state, D(2026, 12, 20, 10, 58)))
        self.assertFalse(rules.backoff_holds(state, D(2026, 12, 20, 11, 30)))

    def test_no_state_or_a_broken_one_holds_nothing(self):
        for state in (None, {}, {'refusals': 2}, {'until': 'yesterday'}, 'junk'):
            self.assertFalse(rules.backoff_holds(state, self.NOW), state)


class TestWhatCameOfIt(unittest.TestCase):
    """The sending list's outcome and reason per invoice, as fixed codes (ZR-957: the screens matched «401» in the
    message text)."""

    def test_the_outcome_tells_cleared_from_reported(self):
        cases = (
            ('Accepted', True, 'cleared'),
            ('Accepted with warnings', True, 'cleared'),
            ('Duplicate', True, 'cleared'),
            ('Accepted', False, 'reported'),
            ('Duplicate', False, 'reported'),
            ('Rejected', True, 'failed'),
            ('Clearance switched off', True, 'failed'),
            ('Resend', True, 'waiting'),
            ('Ready For Batch', False, 'waiting'),
            ('Corrected', False, 'waiting'),
            (None, False, 'waiting'),
            ('', True, 'waiting'),
        )
        for status, standard, expected in cases:
            self.assertEqual(rules.report_outcome(status, standard), expected, (status, standard))

    def test_the_reason_of_each_status_and_answer(self):
        cases = (
            ('Accepted', 200, True, ''),
            ('Accepted with warnings', 202, True, 'warnings'),
            ('Duplicate', 409, True, 'already_at_zatca'),
            ('Rejected', 400, True, 'rejected'),
            ('Clearance switched off', 303, True, 'clearance_switched_off'),
            ('Something new', 418, True, 'failed'),
            ('Ready For Batch', None, False, 'not_sent_yet'),
            (None, None, False, 'not_sent_yet'),
            ('Resend', None, True, 'no_answer'),
            ('Resend', 0, True, 'no_answer'),
            ('Resend', 401, True, 'credentials_refused'),
            ('Resend', 403, True, 'credentials_refused'),
            ('Resend', 429, True, 'authority_busy'),
            ('Resend', 503, True, 'authority_error'),
            ('Resend', 413, True, 'authority_error'),
            ('Corrected', 500, True, 'authority_error'),
        )
        for status, code, attempted, expected in cases:
            reason = rules.send_reason(status, code, attempted)
            self.assertEqual(reason, expected, (status, code, attempted))
            self.assertIn(reason, rules.REASON_CODES)

    def test_every_http_answer_gives_a_known_reason(self):
        for code in (0, 200, 202, 208, 303, 400, 401, 403, 409, 413, 429, 500, 503, 504, 599):
            status = rules.integration_status_for(code)
            self.assertIn(rules.send_reason(status, code, True), rules.REASON_CODES, code)

    def test_the_rule_codes_of_a_rejection_never_its_text(self):
        answer = json.dumps(
            {
                'validationResults': {
                    'errorMessages': [
                        {'code': 'BR-KSA-17', 'message': 'Buyer street Ahmad 5'},
                        {'code': 'BR-CO-13', 'message': 'x'},
                        {'code': 'BR-KSA-17', 'message': 'again'},
                    ],
                    'warningMessages': [{'code': 'BR-KSA-08', 'message': 'w'}],
                }
            }
        )
        self.assertEqual(rules.rule_codes(answer), ['BR-KSA-17', 'BR-CO-13'])
        self.assertEqual(rules.rule_codes(answer, warnings=True), ['BR-KSA-08'])
        self.assertNotIn('Ahmad', ' '.join(rules.rule_codes(answer)))

    def test_the_rule_codes_of_the_older_shapes(self):
        # the 400 path keeps ZATCA's answer as it came: {'errors': [...]} or text naming the codes
        self.assertEqual(rules.rule_codes('{"errors": [{"code": "invalid-invoice-hash"}]}'), ['invalid-invoice-hash'])
        text = 'HTTP 400 {"type":"ERROR","code":"XSD_ZATCA_INVALID","message":"<x/>"} trailing'
        self.assertEqual(rules.rule_codes(text), ['XSD_ZATCA_INVALID'])
        for answer in (None, '', '{}', '[]', 'gateway timeout', '{"errors": "nope"}'):
            self.assertEqual(rules.rule_codes(answer), [], answer)

    def test_an_answer_of_another_shape_names_no_code_and_never_raises(self):
        # review N3: a non-list value must not break the whole sending list
        for answer in (
            '{"errors": 5}',
            '{"errors": {"code": "BR-1"}}',
            '{"validationResults": {"errorMessages": 3}}',
            '{"validationResults": {"warningMessages": null}, "warnings": true}',
            '{"validationResults": [1, 2]}',
        ):
            self.assertEqual(rules.rule_codes(answer), [], answer)
            self.assertEqual(rules.rule_codes(answer, warnings=True), [], answer)

    def test_a_send_that_never_asked_zatca_is_our_side(self):
        # review N5: missing settings, token, secret or XML, or an exception: no HTTP code at all
        cases = (
            ('Ready For Batch', None, 'local_error'),
            ('Resend', None, 'local_error'),
            (None, None, 'local_error'),
            ('Resend', 0, 'no_answer'),
            ('Resend', 401, 'credentials_refused'),
            ('Accepted', 200, ''),
            ('Rejected', 400, 'rejected'),
            ('Accepted', None, ''),  # ZATCA answered and only the save failed: the stored status says it
        )
        for status, code, expected in cases:
            reason = rules.send_now_reason(status, code)
            self.assertEqual(reason, expected, (status, code))
            self.assertIn(reason, rules.REASON_CODES)

    def test_odd_codes_are_dropped_and_the_list_is_capped(self):
        many = [{'code': f'BR-{n:02d}'} for n in range(20)] + [{'code': 'a b<script>'}, {'code': ''}, {'nocode': 1}]
        codes = rules.rule_codes(json.dumps({'validationResults': {'errorMessages': many}}))
        self.assertEqual(codes, [f'BR-{n:02d}' for n in range(rules.MAX_RULE_CODES)])


class TestUnclearedTaxInvoiceRule(unittest.TestCase):
    def test_every_status_is_either_cleared_or_alerted_on_after_an_hour(self):
        # z3 A: a tax invoice is alerted on unless ZATCA holds it (cleared, with warnings, or a duplicate)
        statuses = rules.PENDING_STATUSES + rules.SENT_STATUSES + rules.FAILED_STATUSES
        self.assertEqual(set(rules.UNCLEARED_STATUSES), set(statuses) - set(rules.SENT_STATUSES))
        self.assertEqual(rules.UNCLEARED_ALERT_AFTER_HOURS, 1)
        self.assertGreaterEqual(rules.UNCLEARED_ALERTS_EACH_UP_TO, 1)


class TestArabic(unittest.TestCase):
    """Every message the sending code shows and every field label it added has an Arabic row in ar.csv."""

    HERE = os.path.dirname(os.path.abspath(__file__))
    NEW_FIELDS = {
        'zatca_business_settings': ('sync_with_zatca', 'sync_time', 'last_scheduled_sync', 'sending_paused'),
        'sales_invoice_additional_fields': ('deadline_alert_sent',),
    }

    def _arabic(self):
        with open(os.path.join(self.HERE, 'translations', 'ar.csv'), encoding='utf-8') as f:
            return {row[0]: row[1] for row in csv.reader(f) if len(row) >= 2}

    def _messages(self):
        for module in ('zatca_sending.py', 'zatca_status_query.py'):
            yield from self._messages_of(module)

    def _messages_of(self, module):
        with open(os.path.join(self.HERE, module), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == '_' and node.args:
                if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    yield node.args[0].value

    def _field_texts(self):
        for doctype, fieldnames in self.NEW_FIELDS.items():
            path = os.path.join(self.HERE, 'ksa_compliance', 'doctype', doctype, f'{doctype}.json')
            with open(path, encoding='utf-8') as f:
                fields = {d['fieldname']: d for d in json.load(f)['fields']}
            for fieldname in fieldnames:
                field = fields[fieldname]
                if fieldname == 'sync_with_zatca':
                    # an older field: its label stays as it was; the new modes and the description are new
                    yield from ('At a set time', 'Every 24 hours', field['description'])
                    continue
                yield from (field[k] for k in ('label', 'description') if field.get(k))

    def test_every_sending_message_has_arabic(self):
        arabic = self._arabic()
        messages = sorted(set(self._messages()))
        self.assertIn('Invoice sent to ZATCA. Integration status: {0}', messages)  # send_now's answer
        missing = [m for m in messages if not arabic.get(m) or arabic[m] == m]
        self.assertEqual(missing, [])

    # Generic ERPNext labels the ZATCA reports use; never translated here (see the report label test)
    FROM_ERPNEXT = frozenset({'Grand Total', 'Net Amount', 'From Date', 'To Date'})

    def _report_files(self):
        folder = os.path.join(self.HERE, 'ksa_compliance', 'report')
        for name in sorted(os.listdir(folder)):
            base = os.path.join(folder, name, name)
            if os.path.exists(f'{base}.py'):
                yield name, f'{base}.py', f'{base}.json'

    def test_every_report_label_is_translatable_and_has_arabic(self):
        # A report's column labels, summary labels, chart titles and filter labels are what an admin reads: each a
        # _() of a fixed text (never a bare string, which Frappe shows in English only), each with Arabic in ar.csv
        arabic = self._arabic()
        bare, texts = [], set()
        for name, py, js in self._report_files():
            texts.update(self._messages_of(os.path.relpath(py, self.HERE)))
            with open(py, encoding='utf-8') as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                pairs = []
                if isinstance(node, ast.Dict):
                    pairs = [(k.value, v) for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)]
                elif isinstance(node, ast.Call):
                    pairs = [(k.arg, k.value) for k in node.keywords]
                for key, value in pairs:
                    if key in ('label', 'title') and isinstance(value, ast.Constant) and isinstance(value.value, str):
                        bare.append(f'{name}: {value.value}')
            with open(js, encoding='utf-8') as f:
                report = json.load(f)
            texts.update(d['label'] for d in report.get('filters', []) + report.get('columns', []) if d.get('label'))
        self.assertEqual(bare, [])
        self.assertIn('ZATCA Integration Status', texts)  # the details report's column, read through _()
        # ERPNext's own generic labels take their Arabic from ERPNext or zerone_translation's catalogue: ksa loads
        # after erpnext, so a row here would change every such label on the desk, against the locked glossary
        self.assertEqual(sorted(t for t in self.FROM_ERPNEXT if t in arabic), [])
        missing = sorted(t for t in texts - self.FROM_ERPNEXT if not arabic.get(t) or arabic[t] == t)
        self.assertEqual(missing, [])

    def test_report_totals_follow_the_glossary(self):
        # zerone_translation glossary/registry-ar.csv (locked): Net Total «الإجمالي الصافي», Grand Total «الإجمالي
        # الكلي» with no «شامل الضريبة» added
        arabic = self._arabic()
        self.assertEqual(arabic['Net Total Amount'], 'الإجمالي الصافي')
        self.assertEqual(arabic['Grand Total Amount'], 'الإجمالي الكلي')
        self.assertFalse([en for en, ar in arabic.items() if 'شامل الضريبة' in ar and 'Total' in en])

    def test_every_new_field_has_arabic(self):
        arabic = self._arabic()
        missing = [t for t in self._field_texts() if not arabic.get(t) or arabic[t] == t]
        self.assertEqual(missing, [])

    def test_placeholders_survive_the_translation(self):
        arabic = self._arabic()
        for message in set(self._messages()):
            for placeholder in ('{0}', '{1}'):
                self.assertEqual(placeholder in message, placeholder in arabic.get(message, ''), message)


if __name__ == '__main__':
    unittest.main()
