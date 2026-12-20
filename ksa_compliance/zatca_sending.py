"""Sending invoices to ZATCA: the one locked path every sender goes through, «send now», the status list for the
report, the scheduled sending of simplified invoices and the alert before ZATCA's 24 hour reporting limit.

The rules (which mode sends what and when) live in `zatca_sending_rules`, without Frappe; this module applies them.
"""

from __future__ import annotations

import contextlib
import datetime
import uuid
from typing import Iterator, Optional, cast

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, get_time, getdate, now_datetime
from result import is_ok

from ksa_compliance import logger, openings
from ksa_compliance import zatca_sending_rules as rules
from ksa_compliance import zatca_status_query as status_query

SIAF = 'Sales Invoice Additional Fields'
SETTINGS = 'ZATCA Business Settings'
# Payment Entry: prepayment invoices (custom_prepayment_invoice) only
INVOICE_DOCTYPES = ('Sales Invoice', 'POS Invoice', 'Payment Entry')
BULK_LIMIT = 100
BULK_STATUS_SECONDS = 24 * 3600
BULK_JOB_TIMEOUT = 3480
# «Send all due now» sends at most this many in one run, one at a time (about a second each, well inside the job's
# timeout); what is left stays pending for the next run or the hourly job
ALL_DUE_LIMIT = 1000
# Who may pause a company's automatic sending or send all its due invoices: the role that manages the ZATCA settings,
# with write on that company's settings
SENDING_MANAGER_ROLES = ('System Manager',)
MAX_PAGE_LENGTH = 500
# The sending list's group of records that wait but are never sent (openings.py), apart from rules.STATUS_GROUPS
HELD = 'held'
SEND_LOCK_SECONDS = 300  # well above the API timeout (30 s) and the signing-free submit path
ALERT_ROLES = ('Accounts Manager', 'System Manager')
# Who hears of a tax invoice ZATCA has not cleared: «the accounts users» (owner D-20261124-1010 «z3 A»), a System
# Manager only if they hold an accounts role too
UNCLEARED_ALERT_ROLES = ('Accounts User', 'Accounts Manager')


class ZatcaSendInProgress(frappe.ValidationError):
    pass


# --------------------------------------------------------------------------------------------------------------------
# The locked send path


@contextlib.contextmanager
def _send_lock(siaf_name: str) -> Iterator[bool]:
    """Holds a Redis lock on one additional fields document for the duration of a send; yields whether it was taken.

    The lock is shared by every sender (submission, the hourly and scheduled jobs, «send now»), so two workers never
    send the same invoice at once."""
    with _lock(f'ksa_compliance:zatca_send:{siaf_name}', SEND_LOCK_SECONDS) as acquired:
        yield acquired


@contextlib.contextmanager
def _company_run_lock(company: str) -> Iterator[bool]:
    """Held by a company's «send all due now» run for its whole length, so two runs of a company never overlap."""
    with _lock(f'ksa_compliance:zatca_company_run:{company}', BULK_JOB_TIMEOUT + 120) as acquired:
        yield acquired


@contextlib.contextmanager
def _lock(name: str, seconds: int) -> Iterator[bool]:
    """A Redis lock that only its holder releases; yields whether it was taken."""
    cache = frappe.cache
    key = cache.make_key(name)
    token = uuid.uuid4().hex
    acquired = bool(cache.set(key, token, nx=True, ex=seconds))
    try:
        yield acquired
    finally:
        if acquired:
            current = cache.get(key)
            if current in (token, token.encode()):
                cache.delete(key)


def send_pending(siaf_name: str) -> dict:
    """Sends one pending additional fields document to ZATCA through the existing submit path, under the send lock.

    Returns {'siaf', 'sent', 'outcome', 'integration_status', 'message', 'skipped'}. `skipped` is None when a send was
    made, else 'in_progress' (another worker holds the lock), 'not_pending' (it is already final or gone) or 'opening'
    (held: an opening balance, or a note on one, is not sent; see openings.py).
    `outcome` ('sent' | 'failed' | 'retrying', see rules.send_outcome) and `sent` follow the status the send stored,
    never the call's Ok: submit_to_zatca answers Ok for Rejected, Duplicate and Resend too (Duplicate counts as sent:
    ZATCA already holds the invoice, see rules.ALREADY_AT_ZATCA_STATUSES).
    The outcome is committed before the lock is released, so the next holder sees it."""
    from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields import (
        SalesInvoiceAdditionalFields,
    )

    with _send_lock(siaf_name) as acquired:
        if not acquired:
            status = frappe.db.get_value(SIAF, siaf_name, 'integration_status')
            return _send_result(siaf_name, status, _('A send of this invoice is already in progress'), 'in_progress')

        # A locking read sees the latest committed row whatever this transaction read before.
        row = frappe.db.get_value(
            SIAF,
            siaf_name,
            [
                'docstatus',
                'integration_status',
                'is_latest',
                'invoice_doctype',
                'sales_invoice',
                'business_settings',
                'precomputed_invoice',
            ],
            as_dict=True,
            for_update=True,
        )
        # A superseded draft (a newer additional fields document of the same invoice exists) is never sent: the newer
        # one carries the invoice, with its own UUID, counter and hash
        if not row or row.docstatus != 0 or not row.is_latest or row.integration_status not in rules.PENDING_STATUSES:
            # Nothing written yet: end the transaction so the row lock does not outlive the send lock
            frappe.db.rollback()
            return _send_result(
                siaf_name,
                row.integration_status if row else None,
                _('This invoice is not waiting to be sent'),
                'not_pending',
            )
        if openings.is_held(row.invoice_doctype, row.sales_invoice):
            frappe.db.rollback()
            return _send_result(
                siaf_name, row.integration_status, openings.held_message(row.sales_invoice), 'opening'
            )

        try:
            # Locking read again: a plain read in this transaction could return the row as it was before another
            # worker's send, and saving that stale copy would fail after ZATCA had answered, losing its answer.
            doc = cast(SalesInvoiceAdditionalFields, frappe.get_doc(SIAF, siaf_name, for_update=True))
            # Commit ZATCA's answer as soon as it comes, before the document is saved and submitted (see the except)
            doc.flags.commit_zatca_answer = True
            logger.info(f'Submitting {siaf_name}')
            result = doc.submit_to_zatca()
            message = result.ok_value if is_ok(result) else result.err_value
            logger.info(f'{siaf_name}: {message}')
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            logger.error(f'Error sending {siaf_name} to ZATCA', exc_info=True)
            status = frappe.db.get_value(SIAF, siaf_name, 'integration_status')
            if rules.send_outcome(status) != 'retrying':
                # ZATCA answered and its answer was committed; only saving or submitting the document failed. The
                # stored status is final, so no run sends it again.
                message = _('ZATCA answered ({0}), but saving its answer failed; it will not be sent again').format(
                    _(status)
                )
                return _send_result(siaf_name, status, message, None)
            return _send_result(siaf_name, status, _('Sending failed; it will be tried again'), None)

        status = frappe.db.get_value(SIAF, siaf_name, 'integration_status')
        http_code = doc.flags.get('zatca_http_status_code')
        # The automatic runs back off a sender whose certificate or secret ZATCA refused (ZR-963); every sender's
        # answer counts, «send now» included, so a fixed certificate ends the wait at its first accepted send. Never
        # raises: ZATCA's answer is committed, so this send's result must still be returned.
        note_answer(row, http_code)
        if status == 'Resend' and rules.is_auth_failure(http_code):
            # ZATCA refused the certificate or secret, not the invoice (ZR-468): say what to fix
            message = _(
                'ZATCA refused the certificate or secret (HTTP {0}). Renew the certificate or fix the secret in the '
                'ZATCA settings; the invoice stays pending and will be sent again.'
            ).format(http_code)
        elif is_ok(result) and rules.send_outcome(status) == 'retrying':
            # No usable answer (ZATCA unreachable, busy or timing out): nothing was sent yet, so never say «sent»
            message = _('Sending failed; it will be tried again')
        elif is_ok(result) and status in rules.ALREADY_AT_ZATCA_STATUSES:
            # 208/409: an earlier send reached ZATCA; the integration log keeps this answer as Duplicate
            message = _('ZATCA already has this invoice (Duplicate); there is nothing more to send')
        elif is_ok(result):
            # ZATCA answered: say so in the user's language (the submit path's own text is English, for the log)
            message = _('Invoice sent to ZATCA. Integration status: {0}').format(_(status or ''))
        return _send_result(siaf_name, status, message, None, http_code)


def _send_result(siaf_name, status, message, skipped, http_code: Optional[int] = None) -> dict:
    """`http_code`: ZATCA's HTTP answer to this send (0: none; None: ZATCA was not asked). `reason_code`: why the
    invoice now stands where it does (rules.REASON_CODES), '' when no send was made; the screens read it, not the
    message."""
    outcome = rules.send_outcome(status)
    return {
        'siaf': siaf_name,
        'sent': skipped is None and outcome == 'sent',
        'outcome': outcome if skipped is None else None,
        'integration_status': status or '',
        'message': message,
        'skipped': skipped,
        'http_code': http_code,
        'reason_code': '' if skipped else rules.send_now_reason(status, http_code),
    }


# --------------------------------------------------------------------------------------------------------------------
# Backing off a refused certificate or secret (ZR-963; the rule: rules.next_backoff)
#
# Only the automatic runs' simplified invoices wait: a standard (B2B) invoice is never held (the buyer needs it
# cleared, and there are few), «send now», bulk sends and the «E-Invoicing Sync» button are never held, and new
# credentials (a renewed certificate, a corrected secret) end the sender's wait at once
# (clear_backoff_on_new_credentials, on ZATCA Business Settings and ZATCA EGS).

BACKOFF_CACHE_SECONDS = 48 * 3600  # well above the longest wait (24 hours); a refusal in a row writes it again
# The fields whose change means new credentials, on ZATCA Business Settings and ZATCA EGS (where they exist)
CREDENTIAL_FIELDS = ('security_token', 'secret', 'production_security_token', 'production_secret')


def sender_of(row, resolver: Optional['ModeResolver'] = None) -> str:
    """Whose certificate and secret send this record, the key of the back-off: a device's (an invoice it computed),
    else the unit that signs it, as ZATCABusinessSettings.for_invoice chooses: the unit stored on it while that unit
    is Active, else its company's default unit. 'company:<company>' only when the company has no unit to name (the
    send then fails before ZATCA is asked, so that key never holds anything). A run passes its `resolver`, which
    reads each invoice's company, each stored unit and each company's default unit once per run."""
    resolver = resolver or ModeResolver()
    if row.get('precomputed_invoice'):
        device = frappe.db.get_value('ZATCA Precomputed Invoice', row.get('precomputed_invoice'), 'device_id')
        return f'egs:{device}'
    stored = resolver.unit(row)  # the stored unit while it is an Active unit of the row's company
    if stored:
        return f'unit:{stored}'
    company = resolver.company(row)
    unit = resolver.default_unit(company) if company else None
    return f'unit:{unit}' if unit else f'company:{company}'


def flag_new_credentials(doc, method=None) -> None:
    """doc_events validate of ZATCA Business Settings and ZATCA EGS: marks a save that brings new credentials, for
    clear_backoff_on_new_credentials after it. It must run here: Frappe replaces a Password field with '*' of the same
    length (_save_passwords) after validate, so by on_update a corrected secret of the same length looks unchanged. A
    Password field holding real text (not the '*' mask a loaded document carries) is a new secret; a token is new
    when it changed; a new document is new. Never raises."""
    try:
        new = doc.is_new()
        for field in CREDENTIAL_FIELDS:
            df = doc.meta.get_field(field)
            if not df:
                continue
            value = doc.get(field)
            if df.fieldtype == 'Password':
                new = new or bool(value and not doc.is_dummy_password(value))
            else:
                new = new or doc.has_value_changed(field)
        if new:
            doc.flags.zatca_new_credentials = True
    except Exception:
        logger.error(f'Could not tell whether {doc.doctype} {doc.name} brings new credentials', exc_info=True)


def clear_backoff_on_new_credentials(doc, method=None) -> None:
    """doc_events on_update of ZATCA Business Settings and ZATCA EGS: when the save brought new credentials (an
    onboarding, a production CSID, a renewal, a corrected secret; flag_new_credentials), the sender's wait ends, so the
    next run sends its pending invoices at once instead of after up to 24 hours. Never raises: the save is not the
    back-off's business."""
    try:
        if not doc.flags.get('zatca_new_credentials'):
            return
        if doc.doctype == 'ZATCA EGS':
            senders = [f'egs:{doc.get("unit_common_name")}']
        else:
            senders = [f'unit:{doc.name}', f'company:{doc.get("company")}']
        for sender in senders:
            if sender_backoff(sender) is not None:
                frappe.cache.delete_value(_backoff_key(sender))
                logger.info(f'New ZATCA credentials for {sender}; its back-off ends')
        doc.flags.zatca_new_credentials = False  # this save's; a later save of the same object decides afresh
    except Exception:
        logger.error(f'Could not end the ZATCA back-off of {doc.doctype} {doc.name}', exc_info=True)


def _backoff_key(sender: str) -> str:
    return f'ksa_compliance:zatca_auth_backoff:{sender}'


def sender_backoff(sender: str) -> Optional[dict]:
    """The sender's back-off ({'refusals', 'until'}), or None. Read from Redis each time, never this process's copy:
    a «send now» in another worker may have ended it."""
    state = frappe.cache.get_value(_backoff_key(sender), expires=True, use_local_cache=False)
    return state if isinstance(state, dict) else None


def note_answer(row, http_code: Optional[int]) -> None:
    """Records ZATCA's answer to a send of this record in its sender's back-off. Never raises: a lookup or a cache
    that fails only means the next run tries again, as before."""
    if http_code is None:
        return  # ZATCA was not asked: nothing to record
    sender = None
    try:
        sender = sender_of(row)
        state = sender_backoff(sender)
        new = rules.next_backoff(state, http_code, now_datetime())
        if new == state:
            return
        if new is None:
            frappe.cache.delete_value(_backoff_key(sender))
            logger.info(f'ZATCA took a send of {sender} again; its back-off ends')
            return
        frappe.cache.set_value(_backoff_key(sender), new, expires_in_sec=BACKOFF_CACHE_SECONDS)
        logger.warning(
            f'ZATCA refused the certificate or secret of {sender} ({new["refusals"]} in a row); the automatic '
            f'runs try it again after {new["until"]}'
        )
    except Exception:
        logger.error(f'Could not record the ZATCA back-off of {sender}', exc_info=True)


def held_back(sender: str, now: Optional[datetime.datetime] = None) -> bool:
    """Whether the automatic runs leave this sender alone now (its certificate or secret was refused lately)."""
    try:
        return rules.backoff_holds(sender_backoff(sender), now or now_datetime())
    except Exception:
        logger.error(f'Could not read the ZATCA back-off of {sender}', exc_info=True)
        return False


def send_pending_job(siaf_name: str) -> None:
    """Background job: sends a newly submitted invoice's additional fields."""
    send_pending(siaf_name)


# --------------------------------------------------------------------------------------------------------------------
# Send now


@frappe.whitelist(methods=['POST'])
def send_now(invoice: str, invoice_doctype: str = 'Sales Invoice') -> dict:
    """Sends one invoice's pending ZATCA additional fields now.

    Throws DoesNotExistError, the same for both, if the invoice does not exist or the caller may not read it;
    PermissionError if the caller may not submit it; and ValidationError if it has nothing pending (its status is
    final) or if a send is already running. Returns the invoice's row: {'invoice', 'invoice_doctype', 'siaf', 'sent', 'outcome',
    'integration_status', 'status_group', 'message'}: `sent` is true only when ZATCA accepted it; `outcome` is 'sent',
    'failed' (refused for good: Rejected, Clearance switched off) or 'retrying' (still pending; a later run tries again).
    `http_code` is ZATCA's HTTP answer (0: none); `reason_code` says why it stands there (rules.REASON_CODES, e.g.
    'credentials_refused'), so a screen never reads the code out of the message (ZR-957), and `reason` says it in the
    reader's language (reason_words; the screens' toast after «Send», owner D-20261124-1010 «zatcareason A»)."""
    return _send_now(invoice, invoice_doctype)


@frappe.whitelist(methods=['POST'])
def send_now_bulk(invoices: str | list, invoice_doctype: str = 'Sales Invoice') -> dict:
    """«إرسال المحدد»: queues up to BULK_LIMIT invoices for sending and returns at once.

    One background job per company sends that company's invoices one at a time, as the caller (each send checks the
    caller's read and submit permission again); one invoice's failure does not stop the rest. A company that already
    has a bulk send running is refused rather than queued twice.

    Returns {'bulk_id', 'jobs': [{'company', 'job_id', 'invoices'}], 'refused': [{'invoice', 'invoice_doctype',
    'error'}]}; poll get_bulk_send_status(bulk_id) for the results."""
    from frappe.utils.background_jobs import enqueue

    if invoice_doctype not in INVOICE_DOCTYPES:
        frappe.throw(_('Unsupported invoice type: {0}').format(invoice_doctype))
    names = frappe.parse_json(invoices) if isinstance(invoices, str) else invoices
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        frappe.throw(_('Invoices must be a list of names'))
    names = list(dict.fromkeys(names))
    if len(names) > BULK_LIMIT:
        frappe.throw(_('At most {0} invoices can be sent at once').format(BULK_LIMIT))

    refused, by_company = [], {}
    for name in names:
        company = frappe.db.get_value(invoice_doctype, name, 'company')
        if not company or not frappe.has_permission(invoice_doctype, 'read', doc=name):
            # Unknown and unreadable invoices get the same answer, so the list does not tell which exist
            refused.append(_bulk_error(name, invoice_doctype, _('{0} {1} not found').format(_(invoice_doctype), name)))
            continue
        by_company.setdefault(company, []).append(name)

    bulk_id = uuid.uuid4().hex
    jobs = []
    for company, company_names in by_company.items():
        job_id = _bulk_job_id(company)
        _bulk_put(bulk_id, company, {'status': 'queued', 'invoices': company_names, 'results': []})
        job = enqueue(
            'ksa_compliance.zatca_sending.send_now_bulk_job',
            queue='long',
            timeout=BULK_JOB_TIMEOUT,
            job_id=job_id,
            deduplicate=True,
            bulk_id=bulk_id,
            company=company,
            invoices=company_names,
            invoice_doctype=invoice_doctype,
        )
        if job is None:
            # A bulk send of this company is still queued or running
            frappe.cache.delete_value(_bulk_key(bulk_id, company))
            message = _('A bulk send for {0} is already running; try again when it ends').format(company)
            refused += [_bulk_error(n, invoice_doctype, message) for n in company_names]
            continue
        jobs.append({'company': company, 'job_id': job_id, 'invoices': company_names})

    frappe.cache.set_value(
        _bulk_key(bulk_id),
        {
            'user': frappe.session.user,
            'invoice_doctype': invoice_doctype,
            'companies': [j['company'] for j in jobs],
            'refused': refused,
        },
        expires_in_sec=BULK_STATUS_SECONDS,
    )
    return {'bulk_id': bulk_id, 'jobs': jobs, 'refused': refused}


def send_now_bulk_job(bulk_id: str, company: str, invoices: list[str], invoice_doctype: str) -> None:
    """Background job of send_now_bulk: one company's invoices, one at a time, progress kept for the status poll."""
    state = {'status': 'running', 'invoices': invoices, 'results': []}
    _bulk_put(bulk_id, company, state)
    for name in invoices:
        state['results'].append(_send_for_run(name, invoice_doctype))
        _bulk_put(bulk_id, company, state)
    state['status'] = 'done'
    _bulk_put(bulk_id, company, state)


def _send_for_run(name: str, invoice_doctype: str) -> dict:
    """One invoice of a bulk or all-due run, through send now's checks and locked path; never raises."""
    try:
        return _send_now(name, invoice_doctype)
    except ZatcaSendInProgress as e:
        # Another sender has it in hand: in flight, not failed
        return {'invoice': name, 'invoice_doctype': invoice_doctype, 'outcome': 'retrying', 'message': str(e)}
    except (frappe.PermissionError, frappe.ValidationError) as e:
        return _bulk_error(name, invoice_doctype, str(e) or type(e).__name__)
    except Exception:
        logger.error(f'Error sending {name} to ZATCA', exc_info=True)
        return _bulk_error(name, invoice_doctype, _('Sending failed; it will be tried again'))
    finally:
        # Each refusal queues a message for the desk; the result carries them instead.
        frappe.clear_messages()


@frappe.whitelist(methods=['POST'])
def send_all_due(company: str, invoice_doctype: str = 'Sales Invoice') -> dict:
    """«إرسال كل ما لم يُرسل الآن»: queues a run that sends every invoice of the company still waiting to be sent,
    past send_now_bulk's limit (up to ALL_DUE_LIMIT, oldest first), and returns at once.

    Only a ZATCA manager of a company the caller may read can start it (see _check_sending_manager). The run is the
    company's one bulk job (the same job id as send_now_bulk, so a second run or a bulk send of the company is refused
    while one is queued or running) and holds the company's run lock. It sends one invoice at a time through send
    now's path: the caller's read and submit right checked per invoice, the per-invoice send lock, and a stop when
    ZATCA asks to wait (rules.run_should_stop). It sends while automatic sending is paused: it is a send by hand.

    Returns {'bulk_id', 'jobs': [{'company', 'job_id', 'invoices'}], 'refused': [], 'left'}: `left` counts the due
    invoices past ALL_DUE_LIMIT, sent by a later run. Poll get_bulk_send_status(bulk_id) for the results."""
    from frappe.utils.background_jobs import enqueue

    if invoice_doctype not in INVOICE_DOCTYPES:
        frappe.throw(_('Unsupported invoice type: {0}').format(invoice_doctype))
    _check_sending_manager(company, invoice_doctype)
    frappe.has_permission(invoice_doctype, 'submit', throw=True)

    names = _due_invoices(company, invoice_doctype, ALL_DUE_LIMIT + 1)
    left = max(len(names) - ALL_DUE_LIMIT, 0)
    names = names[:ALL_DUE_LIMIT]

    bulk_id = uuid.uuid4().hex
    job_id = _bulk_job_id(company)
    _bulk_put(bulk_id, company, {'status': 'queued', 'invoices': names, 'results': []})
    job = enqueue(
        'ksa_compliance.zatca_sending.send_all_due_job',
        queue='long',
        timeout=BULK_JOB_TIMEOUT,
        job_id=job_id,
        deduplicate=True,
        bulk_id=bulk_id,
        company=company,
        invoices=names,
        invoice_doctype=invoice_doctype,
    )
    if job is None:
        frappe.cache.delete_value(_bulk_key(bulk_id, company))
        frappe.throw(_('A bulk send for {0} is already running; try again when it ends').format(company))

    frappe.cache.set_value(
        _bulk_key(bulk_id),
        {'user': frappe.session.user, 'invoice_doctype': invoice_doctype, 'companies': [company], 'refused': []},
        expires_in_sec=BULK_STATUS_SECONDS,
    )
    return {
        'bulk_id': bulk_id,
        'jobs': [{'company': company, 'job_id': job_id, 'invoices': names}],
        'refused': [],
        'left': left,
    }


def send_all_due_job(bulk_id: str, company: str, invoices: list[str], invoice_doctype: str) -> None:
    """Background job of send_all_due: under the company's run lock, one invoice at a time, stopping when ZATCA asks
    to wait; what it does not send stays pending."""
    state = {'status': 'running', 'invoices': invoices, 'results': []}
    with _company_run_lock(company) as acquired:
        if not acquired:
            message = _('A bulk send for {0} is already running; try again when it ends').format(company)
            state.update(status='done', results=[_bulk_error(n, invoice_doctype, message) for n in invoices])
            _bulk_put(bulk_id, company, state)
            return

        _bulk_put(bulk_id, company, state)
        outcomes = []
        for name in invoices:
            row = _send_for_run(name, invoice_doctype)
            state['results'].append(row)
            outcomes.append('failed' if 'error' in row else row.get('outcome'))
            if rules.run_should_stop(outcomes):
                message = _('ZATCA asked to wait; the rest stays pending and is sent by the next run')
                state['results'] += [
                    {'invoice': n, 'invoice_doctype': invoice_doctype, 'outcome': 'retrying', 'message': message}
                    for n in invoices[len(state['results']) :]
                ]
                logger.info(f'Send all due for {company} stopped: ZATCA asked to wait')
                break
            _bulk_put(bulk_id, company, state)
        state['status'] = 'done'
        _bulk_put(bulk_id, company, state)


def _due_invoices(company: str, invoice_doctype: str, limit: int) -> list[str]:
    """The company's invoices whose latest additional fields wait to be sent, oldest first, under the caller's
    permissions on the invoice doctype."""
    from frappe.desk.reportview import get_match_cond

    inv = f'`tab{invoice_doctype}`'
    col = _columns(invoice_doctype)
    where = ''.join(f' and {w}' for w in col['where']) + f' and {inv}.name not in %(held)s'
    return frappe.db.sql_list(
        f"""select {inv}.name from {inv} join `tab{SIAF}` siaf on siaf.sales_invoice = {inv}.name
                and siaf.invoice_doctype = %(doctype)s and siaf.is_latest = 1
            where {inv}.docstatus = 1 and {inv}.company = %(company)s
                and siaf.docstatus = 0 and siaf.integration_status in %(pending)s{where}{get_match_cond(invoice_doctype)}
            order by {col['issued_at']} asc, {inv}.name asc
            limit %(limit)s""",
        {
            'doctype': invoice_doctype,
            'company': company,
            'pending': rules.PENDING_STATUSES,
            'held': _held(invoice_doctype),
            'limit': limit,
        },
    )


# --------------------------------------------------------------------------------------------------------------------
# Pausing a company's automatic sending


@frappe.whitelist(methods=['POST'])
def set_sending_paused(company: str, paused: int | str | bool) -> dict:
    """«إيقاف مؤقت»: pauses or resumes a company's automatic sending. While paused the hourly and scheduled jobs skip
    the company and, under Live, simplified invoices, simplified prepayments and fix-rejection regenerations are held
    on submit instead of sent (D-20261124-218); standard invoices are still cleared when issued, and send now and send
    all due still send (D-20261124-210). A send already under way is not stopped: the jobs check the pause before
    each invoice, never during a send. The field is read-only, so this is the one way to change it.

    Only a ZATCA manager of a company the caller may read may set it. Returns {'company', 'sending_paused'}."""
    _check_sending_manager(company)
    paused = 1 if cint(paused) else 0
    # The company's every Active unit (a till's own unit too, K2): the pause is the company's
    units = frappe.get_all(SETTINGS, filters={'company': company, 'status': 'Active'}, pluck='name',
                           order_by='name asc')
    for settings in units:
        if not frappe.has_permission(SETTINGS, 'write', doc=settings):
            raise frappe.PermissionError(_('Not permitted for company {0}').format(company))
    for settings in units:
        frappe.db.set_value(SETTINGS, settings, 'sending_paused', paused)
        frappe.get_doc(SETTINGS, settings).add_comment(
            'Info', _('Automatic ZATCA sending paused') if paused else _('Automatic ZATCA sending resumed')
        )
    return {'company': company, 'sending_paused': paused}


def _check_sending_manager(company: str, invoice_doctype: str = 'Sales Invoice') -> str:
    """The name of the company's active ZATCA settings, if the caller is a ZATCA manager of it: the company is one they
    may read, they have a SENDING_MANAGER_ROLES role and write on those settings. Throws PermissionError otherwise,
    the same for a company that does not exist or has no active settings."""
    refused = frappe.PermissionError(_('Not permitted for company {0}').format(company))
    if not isinstance(company, str) or company not in _readable_zatca_companies(invoice_doctype):
        raise refused
    from ksa_compliance.zatca_unit import default_unit

    # The company's default unit (K2): the one its invoices go to when nothing else chose
    settings = default_unit(company, strict=False)
    if not settings or not cint(frappe.db.get_value(SETTINGS, settings, 'enable_zatca_integration')):
        raise refused
    if not set(SENDING_MANAGER_ROLES) & set(frappe.get_roles()):
        raise refused
    if not frappe.has_permission(SETTINGS, 'write', doc=settings):
        raise refused
    return settings


@frappe.whitelist()
def get_bulk_send_status(bulk_id: str) -> dict:
    """The progress of a send_now_bulk call, for its caller only.

    Returns {'bulk_id', 'done', 'results': [row | {'invoice', 'invoice_doctype', 'error'}], 'sent', 'failed',
    'retrying', 'pending'}: `pending` counts invoices not sent yet; `done` is true when every company's job ended."""
    header = frappe.cache.get_value(_bulk_key(bulk_id)) if isinstance(bulk_id, str) and bulk_id.isalnum() else None
    if not header or (header.get('user') != frappe.session.user and frappe.session.user != 'Administrator'):
        raise frappe.DoesNotExistError(_('Unknown bulk send'))

    results, pending = list(header.get('refused') or []), 0
    for company in header.get('companies') or []:
        state = frappe.cache.get_value(_bulk_key(bulk_id, company)) or {}
        rows = state.get('results') or []
        results += rows
        left = (state.get('invoices') or [])[len(rows) :]
        if state.get('status') == 'done' or not left:
            continue
        if _bulk_job_alive(company):
            pending += len(left)
        else:
            # The job is gone without finishing (worker lost, timeout): nothing more will come for these
            results += [_bulk_error(n, header.get('invoice_doctype'), _('Not sent; try again')) for n in left]

    counts = {'sent': 0, 'failed': 0, 'retrying': 0}
    for row in results:
        counts['failed' if 'error' in row else row.get('outcome') or 'failed'] += 1
    return {'bulk_id': bulk_id, 'done': pending == 0, 'results': results, 'pending': pending, **counts}


def _bulk_error(name, invoice_doctype, message) -> dict:
    return {'invoice': name, 'invoice_doctype': invoice_doctype, 'error': message}


def _bulk_job_id(company: str) -> str:
    return f'ksa_compliance:zatca_bulk_send:{company}'


def _bulk_job_alive(company: str) -> bool:
    from frappe.utils.background_jobs import is_job_enqueued

    return is_job_enqueued(_bulk_job_id(company))


def _bulk_key(bulk_id: str, company: str | None = None) -> str:
    return f'ksa_compliance:zatca_bulk:{bulk_id}' + (f':{company}' if company else '')


def _bulk_put(bulk_id: str, company: str, state: dict) -> None:
    frappe.cache.set_value(_bulk_key(bulk_id, company), state, expires_in_sec=BULK_STATUS_SECONDS)


def _send_now(invoice: str, invoice_doctype: str) -> dict:
    if invoice_doctype not in INVOICE_DOCTYPES:
        frappe.throw(_('Unsupported invoice type: {0}').format(invoice_doctype))

    # An unknown invoice and one the caller may not read get the same answer, so it does not tell which exist (the
    # bulk send answers the same way). Only a caller who can read it learns that submitting is not theirs.
    if not frappe.db.exists(invoice_doctype, invoice) or not frappe.has_permission(
        invoice_doctype, 'read', doc=invoice
    ):
        raise frappe.DoesNotExistError(_('{0} {1} not found').format(_(invoice_doctype), invoice))
    frappe.has_permission(invoice_doctype, 'submit', doc=invoice, throw=True)

    siaf = frappe.db.get_value(
        SIAF,
        {'sales_invoice': invoice, 'invoice_doctype': invoice_doctype, 'is_latest': 1},
        ['name', 'docstatus', 'integration_status'],
        as_dict=True,
    )
    if not siaf:
        frappe.throw(_('{0} has no ZATCA data to send yet').format(invoice))
    if siaf.docstatus != 0 or siaf.integration_status not in rules.PENDING_STATUSES:
        frappe.throw(
            _('{0} cannot be sent again: its ZATCA status is final ({1})').format(
                invoice, _(siaf.integration_status or '')
            )
        )

    result = send_pending(siaf.name)
    if result['skipped'] == 'in_progress':
        frappe.throw(_('{0} is already being sent to ZATCA').format(invoice), exc=ZatcaSendInProgress)
    if result['skipped'] == 'opening':
        frappe.throw(result['message'], openings.OpeningNotAnEInvoice)
    if result['skipped'] == 'not_pending':
        frappe.throw(
            _('{0} cannot be sent again: its ZATCA status is final ({1})').format(
                invoice, _(result['integration_status'])
            )
        )

    return {
        'invoice': invoice,
        'invoice_doctype': invoice_doctype,
        'siaf': result['siaf'],
        'sent': result['sent'],
        'outcome': result['outcome'],
        'integration_status': result['integration_status'],
        'status_group': rules.status_group(result['integration_status']),
        'message': result['message'],
        'http_code': result['http_code'],
        'reason_code': result['reason_code'],
        'reason': reason_words(result['reason_code']),
    }


# --------------------------------------------------------------------------------------------------------------------
# Status list


@frappe.whitelist()
def get_sending_status(
    status_group: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    invoice_type: str | None = None,
    customer: str | None = None,
    company: str | None = None,
    invoice_doctype: str = 'Sales Invoice',
    start: int | str = 0,
    page_length: int | str = 50,
    near_deadline: int | str | bool = 0,
    sort: str = 'newest',
    integration_status: str | list | None = None,
    attempted: int | str | None = None,
    min_amount: float | str | None = None,
    max_amount: float | str | None = None,
    search: str | None = None,
    order_by: str | None = None,
) -> dict:
    """Read-only, paginated list of submitted invoices with their ZATCA status, for the sending report.

    status_group: 'sent' | 'not_sent' | 'failed' | 'held' | None (all). invoice_type: 'Standard' | 'Simplified' | None.
    `held`: how many wait but are never sent (an opening balance, or a note on one; openings.py). They are in no count.
    near_deadline: truthy to list only pending simplified invoices at or past the alert threshold (the rows whose
    `near_deadline` is true); the counts and total follow it.
    integration_status: one stored status ('Resend', ...), a list or a JSON list of them. attempted: 1 for invoices
    ZATCA was asked about at least once, 0 for those never sent. min_amount / max_amount: the invoice total's bounds.
    search: part of the invoice number or of the customer's id or name. The counts and total follow these too.
    order_by: one of zatca_status_query.ORDER_BY ('posting_desc', the default, 'posting_asc', 'deadline',
    'amount_desc', 'amount_asc'); without it, sort: 'newest' (the default) or 'oldest' first.
    Only companies with active ZATCA settings that the user may read are listed, under the invoice's own permissions.
    `paused_companies` names the listed companies whose automatic sending is paused.
    Each row says what came of the invoice and why: `outcome` ('cleared' a standard one ZATCA took, 'reported' a
    simplified one, 'failed', 'waiting' or 'held'), `reason_code` (rules.REASON_CODES), `reason` (those words in the
    reader's language), `rule_codes` (ZATCA's rule codes of a rejection or of its warnings, never its text) and
    `http_code` (ZATCA's latest HTTP answer about it; None when it has none on record).
    """
    if invoice_doctype not in INVOICE_DOCTYPES:
        frappe.throw(_('Unsupported invoice type: {0}').format(invoice_doctype))
    if status_group and status_group not in (*rules.STATUS_GROUPS, HELD):
        frappe.throw(_('Unknown status group: {0}').format(status_group))
    if invoice_type and invoice_type not in ('Standard', 'Simplified'):
        frappe.throw(_('Unknown invoice type: {0}').format(invoice_type))
    order_key = _control(status_query.resolve_order_by, (order_by, sort), _('Unknown sort order: {0}'))
    statuses = _control(status_query.parse_statuses, (integration_status,), _('Unknown ZATCA status: {0}'))
    attempted = _control(status_query.parse_attempted, (attempted,), _('Unknown attempts filter: {0}'))
    min_amount = _control(status_query.parse_amount, (min_amount,), _('Not an amount: {0}'))
    max_amount = _control(status_query.parse_amount, (max_amount,), _('Not an amount: {0}'))
    search = _control(
        status_query.search_pattern,
        (search,),
        _('Search for at most {0} characters').format(status_query.MAX_SEARCH_LENGTH),
    )
    control_conds, control_values = _control(
        status_query.filter_sql,
        (_columns(invoice_doctype), statuses, attempted, min_amount, max_amount, search),
        _('The amount from is above the amount to'),
    )
    frappe.has_permission(invoice_doctype, 'read', throw=True)

    start = max(cint(start), 0)
    page_length = min(max(cint(page_length) or 50, 1), MAX_PAGE_LENGTH)
    companies = _readable_zatca_companies(invoice_doctype)
    if company:
        if company not in companies:
            raise frappe.PermissionError(_('Not permitted for company {0}').format(company))
        companies = [company]

    empty = {
        'data': [],
        'total': 0,
        'counts': {g: 0 for g in rules.STATUS_GROUPS},
        'held': 0,
        'near_deadline': 0,
        'start': start,
        'page_length': page_length,
        'paused_companies': [],
    }
    if not companies:
        return empty

    inv = f'`tab{invoice_doctype}`'
    col = _columns(invoice_doctype)
    values = {'doctype': invoice_doctype, 'companies': tuple(companies), 'start': start, 'page_length': page_length}
    base = [f'{inv}.docstatus = 1', f'{inv}.company in %(companies)s', *col['where']]
    held = _held(invoice_doctype)
    values['held'] = held
    if invoice_doctype != 'Payment Entry':
        # An opening balance, or a note on one, is never sent (openings.py): with no record it is not «not sent»
        base.append(f'(siaf.name is not null or not {openings.never_sent_sql(inv)})')
        values['accepted'] = tuple(rules.SENT_STATUSES)
    if from_date:
        base.append(f'{inv}.posting_date >= %(from_date)s')
        values['from_date'] = getdate(from_date)
    if to_date:
        base.append(f'{inv}.posting_date <= %(to_date)s')
        values['to_date'] = getdate(to_date)
    if customer:
        base.append(f'{col["customer"]} = %(customer)s')
        values['customer'] = customer
    if invoice_type:
        base.append('siaf.invoice_type_transaction like %(type_prefix)s')
        values['type_prefix'] = '01%' if invoice_type == 'Standard' else '02%'
    now = now_datetime()
    if cint(near_deadline):
        base.append(_near_deadline_condition(col))
        values.update(cutoff=rules.alert_cutoff(now), pending=rules.PENDING_STATUSES)
    # The new filters: fixed SQL whose values are parameters, under the same company and match conditions below
    base += control_conds
    values.update(control_values)

    from frappe.desk.reportview import get_match_cond

    match = get_match_cond(invoice_doctype)  # '' or ' and (...)', on the `tabX` table name
    joins = (
        f'from {inv} left join `tab{SIAF}` siaf on siaf.sales_invoice = {inv}.name '
        f'and siaf.invoice_doctype = %(doctype)s and siaf.is_latest = 1'
    )
    group_sql = {g: _group_condition(g) for g in rules.STATUS_GROUPS}
    group_sql['not_sent'] = f'({group_sql["not_sent"]} and {inv}.name not in %(held)s)'
    group_sql[HELD] = f'{inv}.name in %(held)s'
    where = ' and '.join(base) + match

    counts_row = frappe.db.sql(
        'select '
        + ', '.join(f'sum(case when {cond} then 1 else 0 end) as {g}' for g, cond in group_sql.items())
        + f' {joins} where {where}',
        values,
        as_dict=True,
    )[0]
    counts = {g: cint(counts_row.get(g)) for g in group_sql}

    page_where = where + (f' and {group_sql[status_group]}' if status_group else '')
    total = counts[status_group] if status_group else sum(counts.values())
    held_count = counts.pop(HELD)
    rows = frappe.db.sql(
        f"""select {inv}.name as invoice, {inv}.company, {col['customer']} as customer,
                {col['customer_name']} as customer_name, {inv}.posting_date, {col['posting_time']} as posting_time,
                {col['grand_total']} as grand_total, {col['currency']} as currency,
                siaf.name as siaf, siaf.docstatus as siaf_docstatus, siaf.integration_status,
                siaf.invoice_type_transaction, siaf.last_attempt
            {joins} where {page_where}
            order by {status_query.order_by_sql(order_key, col)}
            limit %(page_length)s offset %(start)s""",
        values,
        as_dict=True,
    )

    answers = _latest_answers([row.siaf for row in rows if row.siaf])
    data = [_status_row(row, invoice_doctype, now, held, answers.get(row.siaf)) for row in rows]
    return {
        'data': data,
        'total': total,
        'counts': counts,
        'held': held_count,
        'near_deadline': _count_near_deadline(invoice_doctype, companies, customer, match, now),
        'start': start,
        'page_length': page_length,
        'paused_companies': sorted(
            frappe.get_all(
                SETTINGS,
                filters={'company': ['in', companies], 'status': 'Active', 'sending_paused': 1},
                pluck='company',
            )
        ),
    }


def _control(parse, args: tuple, message: str):
    """parse(*args), with a refused value thrown as a ValidationError in the caller's language. The value is shown
    escaped: the desk renders the message as HTML."""
    from frappe.utils import escape_html

    try:
        return parse(*args)
    except status_query.InvalidControl as e:
        frappe.throw(message.format(escape_html(str(e.args[0] if e.args else ''))[:200]))


def _columns(invoice_doctype: str) -> dict:
    """SQL for the report's columns of each invoice doctype; a Payment Entry is listed only as a prepayment invoice."""
    inv = f'`tab{invoice_doctype}`'
    if invoice_doctype == 'Payment Entry':
        return {
            'name': f'{inv}.name',
            'posting_date': f'{inv}.posting_date',
            'customer': f'{inv}.party',
            'customer_name': f'{inv}.party_name',
            'posting_time': 'null',
            'grand_total': f'{inv}.paid_amount',
            'currency': f'{inv}.paid_from_account_currency',
            'issued_at': f'timestamp({inv}.posting_date)',
            'where': [f'ifnull({inv}.custom_prepayment_invoice, 0) = 1', f"{inv}.party_type = 'Customer'"],
        }
    return {
        'name': f'{inv}.name',
        'posting_date': f'{inv}.posting_date',
        'customer': f'{inv}.customer',
        'customer_name': f'{inv}.customer_name',
        'posting_time': f'{inv}.posting_time',
        'grand_total': f'{inv}.grand_total',
        'currency': f'{inv}.currency',
        'issued_at': f'timestamp({inv}.posting_date, {inv}.posting_time)',
        'where': [f'ifnull({inv}.is_consolidated, 0) = 0'] if invoice_doctype == 'Sales Invoice' else [],
    }


def _group_condition(group: str) -> str:
    def quoted(statuses):
        return ', '.join(frappe.db.escape(s) for s in statuses)

    pending = quoted(rules.PENDING_STATUSES)
    if group == 'sent':
        return f'siaf.integration_status in ({quoted(rules.SENT_STATUSES)})'
    if group == 'not_sent':
        return f"(siaf.name is null or ifnull(siaf.integration_status, '') in ('', {pending}))"
    # Failed: any other status, which only final documents carry
    return (
        f"(siaf.name is not null and ifnull(siaf.integration_status, '') not in "
        f"('', {pending}, {quoted(rules.SENT_STATUSES)}))"
    )


def _held(invoice_doctype: str) -> tuple[str, ...]:
    """The invoices whose waiting record is held (openings.py); never empty, for SQL's «in»."""
    return ('', *(row['invoice'] for row in openings.held_records() if row['doctype'] == invoice_doctype))


def _latest_answers(siafs: list[str], with_message: bool = True) -> dict[str, dict]:
    """ZATCA's latest answer on record about each of these additional fields (its integration log): {siaf:
    {'http_code', 'message'}}. Read here only to derive the reason and the rule codes; the answer's text never
    leaves this module. `with_message` False reads the HTTP code only ('message' None): a caller that needs no rule
    codes (the not-cleared alert) never loads ZATCA's text."""
    if not siafs:
        return {}
    log = '`tabZATCA Integration Log`'
    message = 'l.zatca_message' if with_message else 'null'
    rows = frappe.db.sql(
        f"""select l.invoice_additional_fields_reference as siaf, l.zatca_http_status_code as http_code,
                {message} as message
            from {log} l
            join (select invoice_additional_fields_reference as ref, max(creation) as at from {log}
                where invoice_additional_fields_reference in %(siafs)s group by invoice_additional_fields_reference) m
                on m.ref = l.invoice_additional_fields_reference and m.at = l.creation""",
        {'siafs': tuple(siafs)},
        as_dict=True,
    )
    answers: dict[str, dict] = {}
    for row in rows:
        answers.setdefault(row.siaf, {'http_code': row.http_code, 'message': row.message})
    return answers


def reason_words(reason_code: str) -> str:
    """The reason (rules.REASON_CODES) in the reader's language; '' for none. 'held' has its own words
    (openings.held_message)."""
    words = {
        'not_sent_yet': _('Not sent to ZATCA yet; it waits for its turn'),
        'no_answer': _('ZATCA did not answer, or its answer could not be read; it will be tried again'),
        'authority_busy': _('ZATCA asked to wait (too many requests); it will be tried again'),
        'authority_error': _('ZATCA answered with an error on its side; it will be tried again'),
        'credentials_refused': _(
            'ZATCA refused the certificate or secret, not the invoice; renew the certificate or fix the secret in '
            'the ZATCA settings'
        ),
        'warnings': _('ZATCA accepted it with warnings'),
        'already_at_zatca': _('ZATCA already had this invoice from an earlier send'),
        'rejected': _('ZATCA rejected the invoice; correct it and send it again'),
        'clearance_switched_off': _('ZATCA had switched clearance off; the invoice was not cleared'),
        'failed': _('ZATCA did not take the invoice'),
        'local_error': _(
            'Not sent: a problem on this side stopped it before ZATCA was asked (the ZATCA settings, the certificate '
            'or the invoice data); see the Error Log'
        ),
    }
    return words.get(reason_code, '')


def invoice_reason(invoice_doctype: str, invoice: str) -> dict:
    """Why an invoice's latest ZATCA record stands where it does, as the sending list says it (_status_row):
    {'reason_code', 'reason', 'rule_codes', 'http_code'}, empty when it has no record. For a screen of one invoice
    (zerone_business's invoice banner, owner D-20261124-1010 «zatcareason A»). Not whitelisted: its caller has already
    checked that the reader may read the invoice. ZATCA's answer's text never leaves this module.

    Not covered: a held invoice (an opening balance, or a note on one; openings.py). Its old waiting record gets the
    words of its integration status here (e.g. «not sent yet»), not _status_row's openings.held_message, because the
    held check builds the whole invoice (openings.is_held loads the document and the opening it returns) and this
    answers from the record alone. The one caller asks openings.is_held first and shows its own «held» state, so it
    never asks this for a held invoice; a new caller that may meet one must do the same (review N7 of PR 30)."""
    none = {'reason_code': '', 'reason': '', 'rule_codes': [], 'http_code': None}
    siaf = frappe.db.get_value(
        SIAF,
        {'sales_invoice': invoice, 'invoice_doctype': invoice_doctype, 'is_latest': 1},
        ['name', 'integration_status', 'last_attempt'],
        as_dict=True,
    )
    if not siaf:
        return none
    answer = _latest_answers([siaf.name]).get(siaf.name)
    http_code = answer.get('http_code') if answer else None
    reason_code = rules.send_reason(siaf.integration_status, http_code, attempted=bool(siaf.last_attempt))
    codes = []
    if reason_code in ('rejected', 'warnings') and answer:
        codes = rules.rule_codes(answer.get('message'), warnings=reason_code == 'warnings')
    words = reason_words(reason_code)
    return {'reason_code': reason_code, 'reason': words, 'rule_codes': codes, 'http_code': http_code}


def _status_row(
    row, invoice_doctype: str, now: datetime.datetime, held: tuple[str, ...] = (), answer: Optional[dict] = None
) -> dict:
    has_siaf = bool(row.siaf)
    is_held = row.invoice in held
    group = HELD if is_held else rules.status_group(row.integration_status, has_siaf)
    invoice_type = None
    if has_siaf and row.invoice_type_transaction:
        invoice_type = 'Standard' if rules.is_standard_transaction(row.invoice_type_transaction) else 'Simplified'
    issued_at = _issued_at(row.posting_date, row.posting_time)
    pending_simplified = group == 'not_sent' and invoice_type == 'Simplified'
    http_code = answer.get('http_code') if answer else None
    status = row.integration_status if has_siaf else None
    if is_held:
        outcome, reason_code, codes = HELD, 'held', []
    else:
        outcome = rules.report_outcome(status, invoice_type == 'Standard')
        reason_code = rules.send_reason(status, http_code, attempted=bool(row.last_attempt))
        codes = []
        if reason_code in ('rejected', 'warnings') and answer:
            codes = rules.rule_codes(answer.get('message'), warnings=reason_code == 'warnings')
    return {
        'outcome': outcome,
        'reason_code': reason_code,
        'reason': openings.held_message(row.invoice) if is_held else reason_words(reason_code),
        'rule_codes': codes,
        'http_code': http_code,
        'invoice': row.invoice,
        'invoice_doctype': invoice_doctype,
        'company': row.company,
        'customer': row.customer,
        'customer_name': row.customer_name,
        'posting_date': row.posting_date,
        'posting_time': str(row.posting_time) if row.posting_time is not None else None,
        'grand_total': row.grand_total,
        'currency': row.currency,
        'siaf': row.siaf,
        'integration_status': row.integration_status or '',
        'status_group': group,
        'invoice_type': invoice_type,
        'last_attempt': row.last_attempt,
        # An opening balance, or a note on one, with a record from before openings.py: not sent, and why
        'held': is_held,
        'held_message': openings.held_message(row.invoice) if is_held else '',
        'can_send': has_siaf
        and row.siaf_docstatus == 0
        and row.integration_status in rules.PENDING_STATUSES
        and not is_held,
        'hours_left': rules.hours_left(issued_at, now) if pending_simplified and issued_at else None,
        'near_deadline': pending_simplified and rules.is_near_reporting_limit(issued_at, now),
    }


def _issued_at(posting_date, posting_time) -> Optional[datetime.datetime]:
    if not posting_date:
        return None
    return get_datetime(f'{getdate(posting_date)} {posting_time or "00:00:00"}')


def _count_near_deadline(invoice_doctype, companies, customer, match, now) -> int:
    """Pending simplified invoices at or past the alert threshold (whatever their date), under the same permissions."""
    inv = f'`tab{invoice_doctype}`'
    col = _columns(invoice_doctype)
    values = {
        'doctype': invoice_doctype,
        'companies': tuple(companies),
        'cutoff': rules.alert_cutoff(now),
        'pending': rules.PENDING_STATUSES,
        'held': _held(invoice_doctype),
    }
    conds = ''.join(f' and {w}' for w in col['where'])
    if customer:
        conds += f' and {col["customer"]} = %(customer)s'
        values['customer'] = customer
    return cint(
        frappe.db.sql(
            f"""select count(*) from {inv} join `tab{SIAF}` siaf on siaf.sales_invoice = {inv}.name
                and siaf.invoice_doctype = %(doctype)s and siaf.is_latest = 1
            where {inv}.docstatus = 1 and {inv}.company in %(companies)s
                and {_near_deadline_condition(col)}{conds}{match}""",
            values,
        )[0][0]
    )


def _near_deadline_condition(col: dict) -> str:
    """SQL for a pending simplified invoice at or past the alert threshold; takes %(pending)s, %(cutoff)s, %(held)s."""
    return (
        "(siaf.docstatus = 0 and siaf.integration_status in %(pending)s and siaf.invoice_type_transaction like '02%%'"
        f' and {col["issued_at"]} <= %(cutoff)s and {col["name"]} not in %(held)s)'
    )


def _readable_zatca_companies(invoice_doctype: str, user: str | None = None) -> list[str]:
    """Companies with active, enabled ZATCA settings, limited to those the user's Company permissions allow."""
    companies = sorted(
        set(
            frappe.get_all(
                'ZATCA Business Settings', filters={'enable_zatca_integration': 1, 'status': 'Active'}, pluck='company'
            )
        )
    )
    return [c for c in companies if _user_may_read_company(c, invoice_doctype, user)]


def _user_may_read_company(company: str, invoice_doctype: str, user: str | None = None) -> bool:
    from frappe.core.doctype.user_permission.user_permission import get_user_permissions

    allowed = [
        p
        for p in get_user_permissions(user or frappe.session.user).get('Company', [])
        if not p.get('applicable_for') or p.get('applicable_for') == invoice_doctype
    ]
    return not allowed or any(p.get('doc') == company for p in allowed)


# --------------------------------------------------------------------------------------------------------------------
# Which pending documents a job sends


class ModeResolver:
    """Resolves the company and sending mode of pending additional fields, caching per run. A row's mode and pause
    are its signing unit's (stored on it, `business_settings`, while Active); a row without one, its company's."""

    def __init__(self, now: Optional[datetime.datetime] = None):
        self.now = now or now_datetime()
        self._invoices: dict[tuple[str, str], frappe._dict] = {}
        self._modes: dict[str, str] = {}
        self._unit_modes: dict[str, str] = {}
        self._active_units: dict[tuple[str, str], bool] = {}
        self._devices: dict[str, str] = {}
        self._default_units: dict[str, Optional[str]] = {}

    def _invoice(self, row) -> frappe._dict:
        key = (row.invoice_doctype, row.sales_invoice)
        if key not in self._invoices:
            fields = ['company', 'posting_date'] + (['posting_time'] if row.invoice_doctype != 'Payment Entry' else [])
            self._invoices[key] = (
                frappe.db.get_value(row.invoice_doctype, row.sales_invoice, fields, as_dict=True) or frappe._dict()
            )
        return self._invoices[key]

    def company(self, row) -> Optional[str]:
        return self._invoice(row).get('company')

    def unit(self, row) -> Optional[str]:
        """The unit stored on the row while it is an Active unit of the row's company, else None (the company's)."""
        stored, company = row.get('business_settings'), self.company(row)
        if not stored or not company:
            return None
        if (stored, company) not in self._active_units:
            self._active_units[(stored, company)] = bool(
                frappe.db.exists(SETTINGS, {'name': stored, 'company': company, 'status': 'Active'})
            )
        return stored if self._active_units[(stored, company)] else None

    def default_unit(self, company: str) -> Optional[str]:
        """The company's default unit (zatca_unit.default_unit, not strict: None when there is none or two), once per
        run."""
        from ksa_compliance.zatca_unit import default_unit

        if company not in self._default_units:
            self._default_units[company] = default_unit(company, strict=False)
        return self._default_units[company]

    def paused(self, row) -> bool:
        """Whether the row's unit (else its company) has paused its automatic sending. Read afresh for each row, not
        cached: a pause set during a run holds from the next invoice on (the one being sent finishes)."""
        unit = self.unit(row)
        if unit:
            return bool(cint(frappe.db.get_value(SETTINGS, unit, 'sending_paused')))
        company = self.company(row)
        # The company's pause is set on every Active unit at once (set_sending_paused): any one paused holds
        return bool(
            company and frappe.db.exists(SETTINGS, {'company': company, 'status': 'Active', 'sending_paused': 1})
        )

    def near_reporting_limit(self, row) -> bool:
        inv = self._invoice(row)
        return rules.is_near_reporting_limit(_issued_at(inv.get('posting_date'), inv.get('posting_time')), self.now)

    def mode(self, row) -> str:
        if row.get('precomputed_invoice'):
            # The EGS setting overrides the company's for invoices a device computed
            device = frappe.db.get_value('ZATCA Precomputed Invoice', row.precomputed_invoice, 'device_id')
            if device not in self._devices:
                self._devices[device] = rules.normalize_mode(
                    frappe.db.get_value('ZATCA EGS', {'unit_common_name': device}, 'sync_with_zatca')
                )
            return self._devices[device]

        unit = self.unit(row)
        if unit:
            if unit not in self._unit_modes:
                self._unit_modes[unit] = rules.normalize_mode(frappe.db.get_value(SETTINGS, unit, 'sync_with_zatca'))
            return self._unit_modes[unit]

        company = self.company(row)
        if company not in self._modes:
            from ksa_compliance.ksa_compliance.doctype.zatca_business_settings.zatca_business_settings import (
                ZATCABusinessSettings,
            )

            settings = ZATCABusinessSettings.for_company(company) if company else None
            self._modes[company] = rules.normalize_mode(settings.sync_with_zatca if settings else None)
        return self._modes[company]


def should_send_in_run(row, resolver: ModeResolver, companies: Optional[list[str]]) -> bool:
    """Whether a job run sends this pending row: the hourly run (`companies` None) applies the hourly rule; a
    scheduled run sends everything its companies have pending, device-computed invoices aside (those follow their
    EGS). Neither sends for a company whose automatic sending is paused."""
    if companies is not None:
        return not row.get('precomputed_invoice') and resolver.company(row) in companies and not resolver.paused(row)
    if resolver.paused(row):
        return False
    is_standard = rules.is_standard_transaction(row.get('invoice_type_transaction'))
    mode = resolver.mode(row)
    if rules.hourly_job_sends(mode, is_standard, row.get('integration_status')):
        return True
    return rules.hourly_job_sends(mode, is_standard, row.get('integration_status'), resolver.near_reporting_limit(row))


# --------------------------------------------------------------------------------------------------------------------
# Scheduled sending


def dispatch_scheduled_sending() -> None:
    """Every few minutes: starts the run of each company whose set time or 24 hours have come. Cheap when nothing is
    due; one deduplicated long job per due company, never a job per invoice. A paused company is skipped; its missed
    run is made up once when it resumes."""
    now = now_datetime()
    settings_list = frappe.get_all(
        'ZATCA Business Settings',
        filters={
            'enable_zatca_integration': 1,
            'status': 'Active',
            'sync_with_zatca': ['in', rules.SCHEDULED_MODES],
            'sending_paused': 0,
        },
        fields=['name', 'company', 'sync_with_zatca', 'sync_time', 'last_scheduled_sync'],
    )
    for s in settings_list:
        sync_time = get_time(s.sync_time) if s.sync_time not in (None, '') else None
        last_run = get_datetime(s.last_scheduled_sync) if s.last_scheduled_sync else None
        if not rules.is_scheduled_run_due(s.sync_with_zatca, now, sync_time, last_run):
            continue

        logger.info(f'Scheduled ZATCA sending is due for {s.name} ({s.sync_with_zatca})')
        job = frappe.enqueue(
            'ksa_compliance.background_jobs.sync_e_invoices',
            companies=[s.company],
            queue='long',
            timeout=3480,
            job_id=f'ksa_compliance:zatca_scheduled:{s.name}',
            deduplicate=True,
        )
        if job is None:
            # The previous run of this company is still queued or running (deduplicated). The run is not marked done,
            # so the next check queues it again once that one ends; say so rather than lose the day's run silently.
            logger.warning(f'Scheduled ZATCA sending for {s.name} not queued: its previous run has not ended')
            continue
        # Marked only once queued: a failing enqueue (Redis down) raises above and leaves the run due
        frappe.db.set_value('ZATCA Business Settings', s.name, 'last_scheduled_sync', now, update_modified=False)
        frappe.db.commit()


# --------------------------------------------------------------------------------------------------------------------
# The 24 hour alert


def alert_near_reporting_limit() -> None:
    """Notifies the accounts users of each company, once per invoice, about simplified invoices still not reported
    some hours after their issue (ZATCA's limit being REPORTING_LIMIT_HOURS): ALERT_AFTER_HOURS under Live and
    Batches, SCHEDULED_ALERT_AFTER_HOURS under a scheduled mode, after the safety net has had its runs
    (rules.alert_after_hours)."""
    now = now_datetime()
    candidates = find_near_deadline(now)
    resolver = ModeResolver(now)
    recipients: dict[tuple[str, str], list[str]] = {}
    for row in candidates:
        # One row's failure must not stop the rest: rows come oldest first, so it would fail first on every run and
        # no later invoice would ever be alerted on. It stays unmarked and is tried again next run.
        try:
            if openings.is_held(row.invoice_doctype, row.invoice):
                continue  # never sent (openings.py): no limit runs for it
            threshold = rules.alert_after_hours(resolver.mode(row))
            if not rules.is_near_reporting_limit(get_datetime(row.issued_at), now, threshold):
                continue  # the safety net sends it first; alerted later only if it is still pending
            key = (row.company, row.invoice_doctype)
            if key not in recipients:
                recipients[key] = alert_recipients(row.company, row.invoice_doctype)
            users = recipients[key]
            if users:
                _notify(row, users, now)
            frappe.db.set_value(SIAF, row.siaf, 'deadline_alert_sent', 1, update_modified=False)
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            logger.error(f'Could not alert on {row.invoice_doctype} {row.invoice} ({row.siaf})', exc_info=True)


def find_near_deadline(now: datetime.datetime) -> list:
    """Pending simplified additional fields not alerted on, issued between the lookback floor and the cutoff."""
    return _find_not_alerted(now, rules.alert_cutoff(now), rules.PENDING_STATUSES, standard=False)


def find_uncleared_standard(now: datetime.datetime) -> list:
    """Standard additional fields not cleared (waiting or refused) and not alerted on, at least
    UNCLEARED_ALERT_AFTER_HOURS past the later of the invoice's issue and the record's creation, the record made within
    the lookback. The record's creation counts too: a backdated invoice, a prepayment (issued at its day's midnight) or
    a Fix Rejection record is not «an hour old» the moment it is made, and one posted long ago is still alerted on."""
    cutoff = now - datetime.timedelta(hours=rules.UNCLEARED_ALERT_AFTER_HOURS)
    return _find_not_alerted(now, cutoff, rules.UNCLEARED_STATUSES, standard=True)


def _find_not_alerted(now: datetime.datetime, cutoff: datetime.datetime, statuses: tuple, standard: bool) -> list:
    """The latest additional fields of one invoice type (standard 01, simplified 02; BR-KSA-06) in one of the given
    statuses, not alerted on yet. Simplified ones: issued between the lookback floor and the cutoff (ZATCA's 24 hour
    limit runs from the issue). Standard ones: the later of the issue and the record's creation at or before the
    cutoff, the record created after the floor (find_uncleared_standard; creation is indexed, so the query stays
    bounded). One flag, deadline_alert_sent, serves both alerts: an invoice is of one type only. A refused standard
    record is submitted (docstatus 1) and a waiting one is not; a cancelled one is never alerted on."""
    values = {
        'cutoff': cutoff,
        'floor': now - datetime.timedelta(days=rules.ALERT_LOOKBACK_DAYS),
        'statuses': statuses,
        'transaction': '01%' if standard else '02%',
        'docstatus': (0, 1) if standard else (0,),
    }
    rows = []
    for doctype in ('Sales Invoice', 'POS Invoice', 'Payment Entry'):
        inv = f'`tab{doctype}`'
        issued = (
            f'timestamp({inv}.posting_date)'
            if doctype == 'Payment Entry'
            else f'timestamp({inv}.posting_date, {inv}.posting_time)'
        )
        if standard:
            window = f'greatest({issued}, siaf.creation) <= %(cutoff)s and siaf.creation >= %(floor)s'
        else:
            window = f'{issued} <= %(cutoff)s and {issued} >= %(floor)s'
        rows += frappe.db.sql(
            f"""select siaf.name as siaf, siaf.invoice_doctype, siaf.sales_invoice, siaf.precomputed_invoice,
                    siaf.business_settings, siaf.integration_status, siaf.last_attempt, {inv}.name as invoice,
                    {inv}.company, {issued} as issued_at
                from `tab{SIAF}` siaf join {inv} on {inv}.name = siaf.sales_invoice
                where siaf.invoice_doctype = {frappe.db.escape(doctype)} and siaf.is_latest = 1
                    and siaf.docstatus in %(docstatus)s and ifnull(siaf.deadline_alert_sent, 0) = 0
                    and siaf.integration_status in %(statuses)s and siaf.invoice_type_transaction like %(transaction)s
                    and {window}
                order by issued_at""",
            values,
            as_dict=True,
        )
    return rows


def alert_recipients(company: str, invoice_doctype: str, roles: tuple[str, ...] = ALERT_ROLES) -> list[str]:
    """Enabled system users with one of `roles` (the 24 hour alert's ALERT_ROLES by default) whose Company user
    permissions for `invoice_doctype` allow `company`."""
    users = frappe.get_all(
        'Has Role',
        filters={'role': ['in', roles], 'parenttype': 'User'},
        pluck='parent',
        distinct=True,
    )
    enabled = set(
        frappe.get_all(
            'User', filters={'name': ['in', users or ['']], 'enabled': 1, 'user_type': 'System User'}, pluck='name'
        )
    )
    return sorted(u for u in enabled if u != 'Guest' and _user_may_read_company(company, invoice_doctype, u))


def _notify(row, users: list[str], now: datetime.datetime) -> None:
    from frappe.desk.doctype.notification_log.notification_log import make_notification_logs

    issued_at = get_datetime(row.issued_at)
    left = rules.hours_left(issued_at, now)
    if left > 0:
        subject = _('ZATCA: simplified invoice {0} is not reported yet; {1} hours remain of the 24 hour limit').format(
            row.invoice, left
        )
    else:
        subject = _('ZATCA: simplified invoice {0} is past the 24 hour reporting limit and not reported yet').format(
            row.invoice
        )
    make_notification_logs(
        frappe._dict(
            subject=subject,
            type='Alert',
            document_type=row.invoice_doctype,
            document_name=row.invoice,
            from_user='Administrator',
        ),
        users,
    )


# --------------------------------------------------------------------------------------------------------------------
# The not-cleared tax invoice alert


def alert_uncleared_standard() -> None:
    """Notifies the accounts users (UNCLEARED_ALERT_ROLES, with read access to the company's invoices of that doctype),
    once per invoice, about standard (B2B) tax invoices ZATCA has not cleared, waiting or refused, an hour after they
    were issued and their record made (find_uncleared_standard), with the reason (reason_words). The buyer gets a tax
    invoice only once it is cleared. The 24 hour alert's notification path and once-only flag. Grouped per company and
    invoice doctype: when one run finds more than UNCLEARED_ALERTS_EACH_UP_TO in a group (a ZATCA outage), the group
    gets one alert. Each row is flagged as its alert is made, so a later failure never repeats an earlier alert. The
    alert carries only the invoice, its time and our own reason words: never ZATCA's answer, the XML or a credential
    (only the HTTP code of ZATCA's latest answer is read)."""
    now = now_datetime()
    groups: dict[tuple[str, str], list] = {}
    for row in find_uncleared_standard(now):
        try:
            if openings.is_held(row.invoice_doctype, row.invoice):
                continue  # never sent (openings.py)
        except Exception:
            logger.error(f'Could not check {row.invoice_doctype} {row.invoice} ({row.siaf})', exc_info=True)
            continue
        groups.setdefault((row.company, row.invoice_doctype), []).append(row)
    if not groups:
        return
    answers = _latest_answers([row.siaf for rows in groups.values() for row in rows], with_message=False)
    for (company, invoice_doctype), rows in groups.items():
        # One group's failure must not stop the rest; what was not alerted on stays unflagged for the next run
        try:
            users = alert_recipients(company, invoice_doctype, UNCLEARED_ALERT_ROLES)
            if users and len(rows) > rules.UNCLEARED_ALERTS_EACH_UP_TO:
                _notify_uncleared_together(rows, users)
                _flag_alerted(rows)
                continue
            for row in rows:
                try:
                    if users:
                        _notify_uncleared(row, users, answers.get(row.siaf))
                    _flag_alerted([row])
                except Exception:
                    frappe.db.rollback()
                    logger.error(f'Could not alert on {row.invoice_doctype} {row.invoice} ({row.siaf})', exc_info=True)
        except Exception:
            frappe.db.rollback()
            logger.error(f'Could not alert on not-cleared tax invoices of {company} ({invoice_doctype})', exc_info=True)


def _flag_alerted(rows: list) -> None:
    for row in rows:
        frappe.db.set_value(SIAF, row.siaf, 'deadline_alert_sent', 1, update_modified=False)
    frappe.db.commit()


def _issued_words(row) -> str:
    return f'{get_datetime(row.issued_at):%d-%m-%Y %H:%M}'  # Western digits, as on the e-invoicing page


def _notify_uncleared(row, users: list[str], answer: Optional[dict]) -> None:
    from frappe.desk.doctype.notification_log.notification_log import make_notification_logs

    http_code = answer.get('http_code') if answer else None
    reason = reason_words(rules.send_reason(row.integration_status, http_code, attempted=bool(row.last_attempt)))
    subject = _('ZATCA: tax invoice {0} was issued at {1} and ZATCA has not cleared it yet').format(
        row.invoice, _issued_words(row)
    )
    if reason:
        subject = f'{subject}. {reason}'
    make_notification_logs(
        frappe._dict(
            subject=subject,
            type='Alert',
            document_type=row.invoice_doctype,
            document_name=row.invoice,
            from_user='Administrator',
        ),
        users,
    )


def _notify_uncleared_together(rows: list, users: list[str]) -> None:
    from frappe.desk.doctype.notification_log.notification_log import make_notification_logs

    oldest = min(rows, key=lambda row: get_datetime(row.issued_at))
    subject = _(
        'ZATCA: tax invoices ZATCA has not cleared an hour after their issue: {0}; the oldest is {1}, issued at {2}'
    ).format(len(rows), oldest.invoice, _issued_words(oldest))
    make_notification_logs(
        frappe._dict(
            subject=subject,
            type='Alert',
            document_type=oldest.invoice_doctype,
            document_name=oldest.invoice,
            from_user='Administrator',
        ),
        users,
    )
