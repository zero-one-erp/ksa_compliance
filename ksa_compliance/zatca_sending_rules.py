"""When an invoice's additional fields go to ZATCA: the rules alone, without Frappe, so they can be tested off a site.

A standard (B2B) invoice is cleared at once, whatever the sending mode, because the buyer cannot use it before ZATCA
clears it. A simplified (B2C) invoice is reported according to the mode the business settings name:

- 'Live': on submission;
- 'Batches': the legacy value, by the hourly job (the behaviour of sites that predate the other modes);
- 'At a set time': once a day at the time the settings name, in the site's time zone;
- 'Every 24 hours': 24 hours after the previous scheduled run.

ZATCA expects a simplified invoice to be reported within 24 hours of its issue, so pending ones nearing that limit
raise an alert.
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Literal, Optional

MODE_LIVE = 'Live'
MODE_BATCHES = 'Batches'
MODE_AT_SET_TIME = 'At a set time'
MODE_EVERY_24_HOURS = 'Every 24 hours'
SENDING_MODES = (MODE_LIVE, MODE_BATCHES, MODE_AT_SET_TIME, MODE_EVERY_24_HOURS)
SCHEDULED_MODES = (MODE_AT_SET_TIME, MODE_EVERY_24_HOURS)

# Draft additional fields in these statuses are waiting to be sent
PENDING_STATUSES = ('Ready For Batch', 'Resend', 'Corrected')
ACCEPTED_STATUSES = ('Accepted', 'Accepted with warnings')
# ZATCA answered 208 (Already Reported) or 409 (Conflict): it already holds an invoice with this hash. That happens
# when an earlier send reached ZATCA but its answer was lost (a read timeout gives Resend, then the retry gets this).
# The invoice is at ZATCA, so it counts as sent; its own status and integration log still say Duplicate.
ALREADY_AT_ZATCA_STATUSES = ('Duplicate',)
SENT_STATUSES = ACCEPTED_STATUSES + ALREADY_AT_ZATCA_STATUSES
# Anything else a submitted additional fields document can carry is final: sending it again is refused
FAILED_STATUSES = ('Rejected', 'Clearance switched off')

# What a send came to, from the status it left stored: ZATCA took it, ZATCA refused it for good, or it is still
# pending and a later run tries again (Resend after a network or 5xx error, missing settings, an exception)
SendOutcome = Literal['sent', 'failed', 'retrying']
SEND_OUTCOMES = ('sent', 'failed', 'retrying')

# ZATCA's HTTP answer to a report or clearance and the integration status it leaves. 400 is ZATCA refusing the
# invoice itself: final. 401 and 403 are ZATCA refusing the sender's credentials (an expired or revoked certificate,
# a wrong secret) before it reads the invoice, so the invoice stays pending and is sent again once they are fixed
# (ZR-468, D-20261123-5). 413, 429 and 5xx are passing troubles: pending too.
AUTH_FAILURE_CODES = (401, 403)
_STATUS_BY_HTTP_CODE = {
    200: 'Accepted',
    202: 'Accepted with warnings',
    208: 'Duplicate',
    303: 'Clearance switched off',
    400: 'Rejected',
    401: 'Resend',
    403: 'Resend',
    409: 'Duplicate',
    413: 'Resend',
    429: 'Resend',
    500: 'Resend',
    503: 'Resend',
    504: 'Resend',
}

# Error Log titles of a send that stays pending: a refused certificate or secret has its own, so it is not lost
# among passing network troubles and an admin can tell what to fix
RESEND_LOG_TITLE = 'ZATCA Resend Error'
AUTH_FAILURE_LOG_TITLE = 'ZATCA Certificate or Secret Refused'

StatusGroup = Literal['sent', 'not_sent', 'failed']
STATUS_GROUPS = ('sent', 'not_sent', 'failed')

REPORTING_LIMIT_HOURS = 24
ALERT_AFTER_HOURS = 20
# Under a scheduled mode the safety net sends at ALERT_AFTER_HOURS; the alert comes two hourly runs later
SCHEDULED_ALERT_AFTER_HOURS = 22
# An «At a set time» schedule that never ran starts at the first occurrence the dispatcher sees within this time
FIRST_RUN_GRACE = datetime.timedelta(hours=1)
# Pending invoices issued longer ago than this are not alerted on. It keeps a first run on an old site from flooding
# users, and keeps it inside the retention of the notification log that makes the alert once per invoice. For a
# standard invoice it is counted from its record's creation, so one posted long ago is still alerted on.
ALERT_LOOKBACK_DAYS = 7
# A standard (B2B) tax invoice is cleared when issued, and the buyer gets it only once ZATCA has cleared it. One still
# not cleared this long after its issue (waiting or refused) is alerted on, once (owner, D-20261124-1010 «z3 A»).
UNCLEARED_ALERT_AFTER_HOURS = 1
# The not-cleared tax invoices one run finds for one company and invoice doctype: up to this many get an alert each,
# more get a single alert for them all, so a ZATCA outage does not bury the accounts users in alerts
UNCLEARED_ALERTS_EACH_UP_TO = 2
# Every status of a standard invoice that is not cleared: still waiting, or refused for good
UNCLEARED_STATUSES = PENDING_STATUSES + FAILED_STATUSES


def normalize_mode(value: Optional[str]) -> str:
    """The sending mode a stored value means. Blank or unknown values mean the legacy hourly batches."""
    for mode in SENDING_MODES:
        if (value or '').strip().lower() == mode.lower():
            return mode
    return MODE_BATCHES


def is_standard_transaction(invoice_type_transaction: Optional[str]) -> bool:
    """Whether an additional fields' invoice type transaction ('0100000' / '0200000', BR-KSA-06) is a standard one."""
    return (invoice_type_transaction or '').startswith('01')


_INVOICE_TYPE_CODE_NAME = re.compile(r'<(?:\w+:)?InvoiceTypeCode\b[^>]*?\bname\s*=\s*["\'](\d{7})["\']')


def transaction_from_xml(invoice_xml: Optional[str]) -> Optional[str]:
    """The invoice type transaction ('0100000', '0200000', ...) an invoice's XML names in InvoiceTypeCode/@name, or
    None. Device-computed invoices carry it only there."""
    match = _INVOICE_TYPE_CODE_NAME.search(invoice_xml or '')
    return match.group(1) if match else None


def send_outcome(integration_status: Optional[str]) -> SendOutcome:
    """What a send came to, judged by the status it stored (submit_to_zatca answers Ok for every reply ZATCA gave)."""
    if integration_status in SENT_STATUSES:
        return 'sent'
    if not integration_status or integration_status in PENDING_STATUSES:
        return 'retrying'
    return 'failed'


def send_on_submit(mode: Optional[str], is_standard: bool, paused: bool = False) -> bool:
    """Whether a newly created additional fields document is sent at once: a standard one always (it is cleared when
    issued), a simplified one only under Live and only while the company's automatic sending is not paused
    (D-20261124-218)."""
    return is_standard or (not paused and normalize_mode(mode) == MODE_LIVE)


def hourly_job_sends(
    mode: Optional[str], is_standard: bool, integration_status: Optional[str], near_reporting_limit: bool = False
) -> bool:
    """Whether the hourly job sends a pending additional fields document.

    Under a scheduled mode a simplified invoice that was never attempted waits for its scheduled run, unless it is
    already near the 24 hour reporting limit (a run every 24 hours alone could miss it). One already attempted
    (Resend, Corrected) is retried hourly, so a transient failure does not cost it another day."""
    if is_standard or near_reporting_limit:
        return True
    if normalize_mode(mode) not in SCHEDULED_MODES:
        return True
    return integration_status != 'Ready For Batch'


def is_scheduled_run_due(
    mode: Optional[str],
    now: datetime.datetime,
    sync_time: Optional[datetime.time],
    last_run: Optional[datetime.datetime],
) -> bool:
    """Whether a scheduled run of the given mode is due at `now`, the previous one having started at `last_run`.

    All times are the site's naive local times."""
    mode = normalize_mode(mode)
    if mode == MODE_AT_SET_TIME:
        if sync_time is None:
            return False
        # The latest occurrence of the set time at or before `now`: yesterday's when today's has not come yet. The
        # dispatcher checks every few minutes, so a time after its last check of the day (23:56 with checks at
        # 23:55 and 00:00) is caught by the first check of the next day instead of never.
        occurrence = latest_occurrence(now, sync_time)
        if last_run is None:
            # Never ran: the first run follows an occurrence, not the moment the mode was chosen
            return now - occurrence < FIRST_RUN_GRACE
        return last_run < occurrence

    if mode == MODE_EVERY_24_HOURS:
        return last_run is None or now - last_run >= datetime.timedelta(hours=24)

    return False


def latest_occurrence(now: datetime.datetime, at: datetime.time) -> datetime.datetime:
    """The latest moment at or before `now` whose time of day is `at`."""
    today = datetime.datetime.combine(now.date(), at)
    return today if today <= now else today - datetime.timedelta(days=1)


def alert_after_hours(mode: Optional[str]) -> float:
    """Hours after its issue at which a pending simplified invoice raises the reporting-limit alert.

    Under Live and Batches the hourly job sends everything pending, so one still pending at ALERT_AFTER_HOURS is
    stuck and alerted on then. Under a scheduled mode an invoice issued shortly after a run waits for the safety net
    (the hourly job sends it at ALERT_AFTER_HOURS, see hourly_job_sends): that is routine, so the alert waits
    until the net has had its runs and fires only for what is still pending after them."""
    if normalize_mode(mode) in SCHEDULED_MODES:
        return SCHEDULED_ALERT_AFTER_HOURS
    return ALERT_AFTER_HOURS


def status_group(integration_status: Optional[str], has_additional_fields: bool = True) -> StatusGroup:
    """The report's group for an invoice whose latest additional fields carry `integration_status`."""
    if not has_additional_fields or not integration_status or integration_status in PENDING_STATUSES:
        return 'not_sent'
    if integration_status in SENT_STATUSES:
        return 'sent'
    return 'failed'


def statuses_for_group(group: StatusGroup) -> tuple[str, ...]:
    if group == 'sent':
        return SENT_STATUSES
    if group == 'not_sent':
        return PENDING_STATUSES
    if group == 'failed':
        return FAILED_STATUSES
    raise ValueError(f'Unknown status group: {group}')


def alert_cutoff(now: datetime.datetime, alert_after_hours: float = ALERT_AFTER_HOURS) -> datetime.datetime:
    """Pending simplified invoices issued at or before this time are close to (or past) the reporting limit."""
    return now - datetime.timedelta(hours=alert_after_hours)


def is_near_reporting_limit(
    issued_at: Optional[datetime.datetime], now: datetime.datetime, alert_after_hours: float = ALERT_AFTER_HOURS
) -> bool:
    return issued_at is not None and issued_at <= alert_cutoff(now, alert_after_hours)


def hours_left(issued_at: datetime.datetime, now: datetime.datetime) -> float:
    """Hours left before the 24 hour reporting limit; negative once it has passed."""
    deadline = issued_at + datetime.timedelta(hours=REPORTING_LIMIT_HOURS)
    return round((deadline - now).total_seconds() / 3600, 1)


# A run that sends many invoices at once («send all due now») stops after this many retrying answers in a row:
# ZATCA answers 429 (too many requests) and 5xx with Resend, so it is asking to wait. What is left stays pending for
# the next run or the hourly job.
RUN_STOP_AFTER_RETRYING = 3


def run_should_stop(outcomes: list[SendOutcome]) -> bool:
    """Whether a run that has had these send outcomes, in order, should stop and leave the rest for later."""
    tail = outcomes[-RUN_STOP_AFTER_RETRYING:]
    return len(tail) == RUN_STOP_AFTER_RETRYING and all(o == 'retrying' for o in tail)


def integration_status_for(http_code: Optional[int]) -> str:
    """The integration status a ZATCA answer with this HTTP code leaves. No code (no answer) or an unknown non-2xx
    code is Resend: the invoice stays pending."""
    if http_code and http_code in _STATUS_BY_HTTP_CODE:
        return _STATUS_BY_HTTP_CODE[http_code]
    if http_code and 200 <= http_code < 300:
        return 'Accepted'
    return 'Resend'


def is_auth_failure(http_code: Optional[int]) -> bool:
    """Whether ZATCA refused the sender's certificate or secret rather than the invoice."""
    return http_code in AUTH_FAILURE_CODES


def resend_log(http_code: Optional[int], invoice: str, siaf: str) -> tuple[str, str]:
    """The Error Log title and message of a send that left the invoice pending (Resend)."""
    if is_auth_failure(http_code):
        return AUTH_FAILURE_LOG_TITLE, (
            f'ZATCA refused the certificate or secret (HTTP {http_code}) when sending invoice {invoice} through '
            f'{siaf}. ZATCA did not read the invoice. Renew the certificate (CSID) or fix the secret in '
            "ZATCA Business Settings (or in the device's ZATCA EGS); the invoice stays pending and is sent again "
            'by the next run or by «Send now».'
        )
    return RESEND_LOG_TITLE, f"Sending invoice {invoice} through {siaf} failed with 'Resend' status."


# --------------------------------------------------------------------------------------------------------------------
# Backing off a refused certificate or secret (ZR-963)
#
# ZATCA refusing the sender's certificate or secret (401/403) refuses every invoice of that sender alike, and no
# number of tries helps until an admin fixes them. The automatic runs (hourly and scheduled) therefore try one invoice
# of that sender and leave the rest; after each refusal in a row they wait longer before trying again: 1, 2, 4, 8 and
# 16 hours, then once a day. Any answer ZATCA gives about an invoice itself ends the wait. «Send now» is never held
# back: it is how an admin tries again once the certificate or secret is fixed.
AUTH_BACKOFF_HOURS = (1, 2, 4, 8, 16, 24)
# The hourly job starts a little after the hour or a little before; a wait of «1 hour» must not skip that run too
BACKOFF_SLACK = datetime.timedelta(minutes=5)


def auth_backoff(refusals: int) -> datetime.timedelta:
    """How long the automatic runs leave a sender alone after `refusals` refusals in a row of its credentials."""
    if refusals <= 0:
        return datetime.timedelta(0)
    return datetime.timedelta(hours=AUTH_BACKOFF_HOURS[min(refusals, len(AUTH_BACKOFF_HOURS)) - 1])


def next_backoff(state: Optional[dict], http_code: Optional[int], now: datetime.datetime) -> Optional[dict]:
    """A sender's back-off after a send that got `http_code`: {'refusals', 'until' (ISO time)}, or None for none.

    A refused certificate or secret adds a refusal, but only once the current wait has ended: refusals during a wait
    (sends at submission, «send now») leave it as it is, so the steps follow time, not how many invoices were made.
    Any other answer from ZATCA (2xx, 3xx, 400, 409, 429, 5xx) ends the back-off; no answer at all (code 0 or None: a
    timeout, an unreadable answer) changes nothing."""
    if is_auth_failure(http_code):
        if backoff_holds(state, now):
            return state
        refusals = int((state or {}).get('refusals') or 0) + 1
        return {'refusals': refusals, 'until': (now + auth_backoff(refusals)).isoformat()}
    if http_code:
        return None
    return state


def backoff_holds(state: Optional[dict], now: datetime.datetime) -> bool:
    """Whether the automatic runs still leave the sender alone at `now` (a run starting up to BACKOFF_SLACK early is
    the try)."""
    if not isinstance(state, dict) or not state.get('until'):
        return False
    try:
        until = datetime.datetime.fromisoformat(str(state['until']))
    except ValueError:
        return False
    return now < until - BACKOFF_SLACK


# --------------------------------------------------------------------------------------------------------------------
# What came of each invoice, and why (the sending report)

ReportOutcome = Literal['cleared', 'reported', 'failed', 'waiting']
REPORT_OUTCOMES = ('cleared', 'reported', 'failed', 'waiting')

# Why an invoice stands where it does, as a fixed code the screens can rely on (ZR-957: they matched «401» in the
# message text). '' for an invoice ZATCA accepted without a remark.
REASON_CODES = (
    '',
    'not_sent_yet',  # waiting: ZATCA was never asked about it
    'no_answer',  # waiting: ZATCA did not answer, or its answer could not be read
    'authority_busy',  # waiting: ZATCA answered 429 (too many requests)
    'authority_error',  # waiting: ZATCA answered with an error of its own (5xx, 413, another code)
    'credentials_refused',  # waiting: ZATCA refused the certificate or secret (401/403), not the invoice
    'warnings',  # accepted with warnings
    'already_at_zatca',  # Duplicate (208/409): an earlier send reached ZATCA
    'rejected',  # ZATCA refused the invoice itself (400)
    'clearance_switched_off',  # 303: ZATCA had switched clearance off
    'failed',  # any other final status
    'held',  # never sent: an opening balance, or a note on one (openings.py); the list sets it, not send_reason
    'local_error',  # a send stopped on this side before ZATCA was asked (settings, credentials, XML, an exception)
)
MAX_RULE_CODES = 10
_RULE_CODE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
_RULE_CODE_IN_TEXT = re.compile(r'"code"\s*:\s*"([^"]{1,64})"')


def report_outcome(integration_status: Optional[str], is_standard: bool) -> ReportOutcome:
    """«cleared» (a standard invoice ZATCA took), «reported» (a simplified one), «failed» (final, not taken) or
    «waiting» (no record yet, or pending)."""
    if integration_status in SENT_STATUSES:
        return 'cleared' if is_standard else 'reported'
    if not integration_status or integration_status in PENDING_STATUSES:
        return 'waiting'
    return 'failed'


def send_reason(integration_status: Optional[str], http_code: Optional[int], attempted: bool) -> str:
    """The reason code (REASON_CODES) of an invoice whose latest record carries `integration_status`, ZATCA's latest
    answer about it having been `http_code` (None when none is on record). `attempted`: it was sent at least once."""
    if integration_status == 'Accepted':
        return ''
    if integration_status == 'Accepted with warnings':
        return 'warnings'
    if integration_status in ALREADY_AT_ZATCA_STATUSES:
        return 'already_at_zatca'
    if integration_status == 'Rejected':
        return 'rejected'
    if integration_status == 'Clearance switched off':
        return 'clearance_switched_off'
    if integration_status and integration_status not in PENDING_STATUSES:
        return 'failed'
    if http_code is None:
        return 'no_answer' if attempted else 'not_sent_yet'
    if is_auth_failure(http_code):
        return 'credentials_refused'
    if not http_code:
        return 'no_answer'
    if http_code == 429:
        return 'authority_busy'
    return 'authority_error'


def send_now_reason(integration_status: Optional[str], http_code: Optional[int]) -> str:
    """The reason code of a send just made: as send_reason, except that a send which left the invoice pending without
    asking ZATCA (`http_code` None: missing settings, token or secret, no signed XML, an exception) is our side's
    failure, 'local_error', not ZATCA's silence."""
    if http_code is None and (not integration_status or integration_status in PENDING_STATUSES):
        return 'local_error'
    return send_reason(integration_status, http_code, attempted=True)


def rule_codes(zatca_message: Optional[str], warnings: bool = False) -> list[str]:
    """ZATCA's rule codes (BR-KSA-17, BR-CO-13, ...) in its stored answer: its errors, or with `warnings` its
    warnings. Only the codes, never the answer's text (it can carry the invoice). At most MAX_RULE_CODES, in order,
    each once; [] when the answer names none or cannot be read."""
    text = zatca_message or ''
    found: list[str] = []
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        results = data.get('validationResults')
        results = results if isinstance(results, dict) else {}
        items = []
        nested = results.get('warningMessages' if warnings else 'errorMessages')
        for value in (nested, data.get('warnings' if warnings else 'errors')):
            if isinstance(value, list):  # any other shape names no code, and never breaks the list
                items += value
        found = [str(item.get('code')) for item in items if isinstance(item, dict) and item.get('code')]
    elif not warnings:
        # Not JSON (an HTTP error's answer is stored as it came): the codes it names, if any
        found = _RULE_CODE_IN_TEXT.findall(text)
    codes: list[str] = []
    for code in found:
        if _RULE_CODE.fullmatch(code) and code not in codes:
            codes.append(code)
        if len(codes) == MAX_RULE_CODES:
            break
    return codes
