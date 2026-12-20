import datetime
from typing import Optional, cast

import frappe
from frappe.query_builder import DocType
from pypika import Order
from pypika.queries import QueryBuilder

from ksa_compliance import logger
from ksa_compliance.zatca_sending_rules import PENDING_STATUSES, is_standard_transaction
from ksa_compliance.zatca_sending import ModeResolver, held_back, send_pending, sender_of, should_send_in_run


# The roles that may start a sending run by hand: the same rule as D-20261124-209 for the sending controls
QUEUE_MANAGER_ROLES = ('System Manager',)


def _check_queue_manager() -> None:
    """Throws PermissionError unless the caller is a ZATCA manager: a QUEUE_MANAGER_ROLES role and write on ZATCA
    Business Settings (D-20261124-209)."""
    if not set(QUEUE_MANAGER_ROLES) & set(frappe.get_roles()) or not frappe.has_permission(
        'ZATCA Business Settings', 'write'
    ):
        raise frappe.PermissionError(frappe._('Not permitted'))


@frappe.whitelist(methods=['POST'])
def add_batch_to_background_queue(check_date=datetime.date.today()):
    """The «E-Invoicing Sync» page's button: queues the hourly sending run now. POST only, for a ZATCA manager (I1 of
    the PR 7 security review); the run itself sends only what is pending."""
    _check_queue_manager()
    try:
        logger.info('Start Enqueue E-Invoices')
        frappe.enqueue(
            'ksa_compliance.background_jobs.sync_e_invoices',
            check_date=check_date,
            queue='long',
            timeout=3480,  # 58 minutes, so that we can run it hourly
            job_name='Sync E-Invoices',
            deduplicate=True,
            job_id=f'Sending invoices {check_date}',
            # A person asked for this run: like «send now», it is never held back by a refused certificate's wait
            ignore_backoff=True,
        )
    except Exception as ex:
        logger.error('An error occurred queueing the job', exc_info=ex)


def sync_e_invoices(
    check_date: Optional[datetime.datetime | datetime.date] = None,
    batch_size: int = 100,
    dry_run: bool = False,
    companies: Optional[list[str]] = None,
    ignore_backoff: bool = False,
):
    """Sends pending additional fields to ZATCA.

    Without `companies` this is the hourly run: it sends standard invoices, and simplified ones whose company sends
    live or in (legacy) batches; under a scheduled mode it only retries simplified ones already attempted. With
    `companies` it is those companies' scheduled run and sends everything they have pending. Neither sends for a
    company whose automatic sending is paused (ZATCA Business Settings, sending_paused). Neither sends for a sender
    whose certificate or secret ZATCA refused lately, until its back-off ends (zatca_sending_rules.next_backoff,
    ZR-963): one try per back-off, not two calls and two log rows per pending invoice every hour. The back-off never
    holds a standard (B2B) invoice, nor a run a person started (`ignore_backoff`, the «E-Invoicing Sync» button)."""
    prefix = '[Dry run] ' if dry_run else ''
    waiting: set[str] = set()  # the senders this run leaves alone, each logged once
    run = f'scheduled run for {companies}' if companies is not None else 'hourly run'
    logger.info(f'{prefix}Syncing with ZATCA in batches of {batch_size} ({run})')
    resolver = ModeResolver()
    if check_date:
        logger.info(f'{prefix}Limiting sync to >= date: {check_date}')

    # We can't use a numerical offset and increment it by the number of records because of the nature of the query.
    # We're querying for draft sales invoice additional fields then submitting them. Let's say we start with offset 0
    # and get 100 sales invoice additional fields. We submit the 100 and increase the offset to 100. Then we query
    # for a 100 **draft** sales invoice additional fields with offset 100, which skips a 100 draft additional sales
    # invoice fields because the 100 that we wanted to skip are now submitted, not draft.
    #
    # If we kept the offset at 0, the loop would never terminate in dry_run mode because we never update status.
    #
    # The solution is to use the creation date itself as an offset/filter. We sort by it ascending, so after every
    # batch we can query for fields whose creation > the last creation in the previous batch
    if isinstance(check_date, datetime.date):
        offset = cast(Optional[datetime.datetime], datetime.datetime.combine(check_date, datetime.time.min))
    else:
        offset = cast(Optional[datetime.datetime], check_date)

    while True:
        query = build_query(offset, batch_size)
        additional_field_docs = query.run(as_dict=True)
        if not additional_field_docs:
            break

        logger.info(f'{prefix}Syncing {len(additional_field_docs)} after date/time {offset}')
        offset = additional_field_docs[-1].creation

        for doc in additional_field_docs:
            try:
                if not should_send_in_run(doc, resolver, companies):
                    continue

                # A sender whose certificate or secret ZATCA refused lately is left alone until its back-off ends
                # (ZR-963): its first invoice in a run is the one try, the rest wait (send_pending records each answer).
                # Never a standard (B2B) invoice, which the buyer needs cleared, and never in a run a person started.
                may_wait = not ignore_backoff and not is_standard_transaction(doc.get('invoice_type_transaction'))
                sender = sender_of(doc, resolver) if may_wait else None
                if sender and held_back(sender):
                    if sender not in waiting:
                        waiting.add(sender)
                        logger.info(f'{prefix}{sender}: its certificate or secret was refused lately; not sent now')
                    continue

                logger.info(f'{prefix}Submitting {doc.name}')
                if dry_run:
                    continue

                # Locked, re-checked and committed: a send already running elsewhere is skipped, not repeated
                result = send_pending(doc.name)
                logger.info(f'{prefix}{doc.name}: {result["message"]}')
            except Exception:
                logger.error(f'{prefix}Error submitting {doc.name}', exc_info=True)
                frappe.db.rollback()

    logger.info(f'{prefix}Sync Done')


def build_query(check_date: Optional[datetime.datetime], limit: int) -> QueryBuilder:
    batch_status = list(PENDING_STATUSES)
    doctype = DocType('Sales Invoice Additional Fields')
    query = (
        frappe.qb.from_(doctype)
        .select(
            doctype.name,
            doctype.creation,
            doctype.invoice_doctype,
            doctype.sales_invoice,
            doctype.integration_status,
            doctype.invoice_type_transaction,
            doctype.precomputed_invoice,
            doctype.business_settings,
        )
        .where((doctype.integration_status.isin(batch_status)) & (doctype.docstatus == 0) & (doctype.is_latest == 1))
    )
    if check_date:
        query = query.where(doctype.creation > check_date)
    query = query.orderby(doctype.creation, order=Order.asc).limit(limit)
    return query
