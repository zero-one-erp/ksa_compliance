"""The sending status list's filters, search and sort as whitelists and fixed SQL, without Frappe, so the rules that
keep the caller's input out of the SQL can be tested off a site.

- Every value the caller gives goes to the database as a parameter (`%(zs_...)s`), never into the SQL text.
- The sort is a key from ORDER_BY, mapped to a fixed ORDER BY clause; anything else is refused.
- The search escapes LIKE's wildcards, so «%» and «_» match themselves.

`col` is the status list's column SQL for one invoice doctype (`zatca_sending._columns`): our own fixed text.
"""

from __future__ import annotations

import json
import math
from typing import Any, Optional

from ksa_compliance import zatca_sending_rules as rules

INTEGRATION_STATUSES = (*rules.PENDING_STATUSES, *rules.SENT_STATUSES, *rules.FAILED_STATUSES)

# The status list's sort keys: posting date (newest, the default, or oldest first), the nearest deadline first, or
# the amount (highest or lowest first)
ORDER_BY = ('posting_desc', 'posting_asc', 'deadline', 'amount_desc', 'amount_asc')
# The older `sort` argument, kept for its callers
SORT_TO_ORDER_BY = {'newest': 'posting_desc', 'oldest': 'posting_asc'}
DEFAULT_ORDER_BY = 'posting_desc'

MAX_SEARCH_LENGTH = 140
INTEGRATION_LOG = '`tabZATCA Integration Log`'


class InvalidControl(ValueError):
    """A filter, search or sort value the status list does not accept."""


def parse_statuses(value: Any) -> tuple[str, ...]:
    """The integration statuses to list: one status, a list of them or a JSON list; blank means every status."""
    if value is None or value == '':
        return ()
    if isinstance(value, str) and value.lstrip().startswith('['):
        try:
            value = json.loads(value)
        except ValueError:
            raise InvalidControl(value) from None
    values = [value] if isinstance(value, str) else value
    if not isinstance(values, (list, tuple)) or not all(isinstance(v, str) for v in values):
        raise InvalidControl(value)
    for status in values:
        if status not in INTEGRATION_STATUSES:
            raise InvalidControl(status)
    return tuple(dict.fromkeys(values))


def parse_attempted(value: Any) -> Optional[bool]:
    """1: only invoices ZATCA was asked about at least once; 0: only those never sent; blank: all."""
    if value is None or value == '':
        return None
    if value in (1, '1', True):
        return True
    if value in (0, '0', False):
        return False
    raise InvalidControl(value)


def parse_amount(value: Any) -> Optional[float]:
    """An amount bound; blank means none. Negative amounts are allowed (credit notes)."""
    if value is None or value == '':
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise InvalidControl(value)
    try:
        amount = float(value)
    except ValueError:
        raise InvalidControl(value) from None
    if not math.isfinite(amount):
        raise InvalidControl(value)
    return amount


def escape_like(text: str) -> str:
    """`text` with LIKE's escape character and wildcards escaped (MariaDB's default escape is the backslash)."""
    return text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def search_pattern(text: Any) -> Optional[str]:
    """The LIKE pattern for a search by invoice number or customer, or None for no search."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise InvalidControl(text)
    text = text.strip()
    if not text:
        return None
    if len(text) > MAX_SEARCH_LENGTH:
        raise InvalidControl(text)
    return f'%{escape_like(text)}%'


def filter_sql(
    col: dict,
    statuses: tuple[str, ...] = (),
    attempted: Optional[bool] = None,
    min_amount: Optional[float] = None,
    max_amount: Optional[float] = None,
    search: Optional[str] = None,
) -> tuple[list[str], dict]:
    """The WHERE conditions and their parameters for the new filters. The conditions take the list's
    %(doctype)s too. `search` is a pattern from search_pattern."""
    if min_amount is not None and max_amount is not None and min_amount > max_amount:
        raise InvalidControl((min_amount, max_amount))

    conds: list[str] = []
    values: dict = {}
    if statuses:
        conds.append('siaf.integration_status in %(zs_statuses)s')
        values['zs_statuses'] = tuple(statuses)
    if attempted is not None:
        # Each send ZATCA answered leaves an integration log on the invoice, whatever generation sent it
        logged = (
            f'exists (select 1 from {INTEGRATION_LOG} zil where zil.invoice_reference = {col["name"]}'
            ' and zil.invoice_doctype = %(doctype)s)'
        )
        conds.append(logged if attempted else f'not {logged}')
    if min_amount is not None:
        conds.append(f'{col["grand_total"]} >= %(zs_min_amount)s')
        values['zs_min_amount'] = min_amount
    if max_amount is not None:
        conds.append(f'{col["grand_total"]} <= %(zs_max_amount)s')
        values['zs_max_amount'] = max_amount
    if search:
        conds.append(
            f'({col["name"]} like %(zs_search)s or {col["customer"]} like %(zs_search)s'
            f' or {col["customer_name"]} like %(zs_search)s)'
        )
        values['zs_search'] = search
    return conds, values


def resolve_order_by(order_by: Any, sort: Any = 'newest') -> str:
    """The sort key: `order_by` when given, else the older `sort` ('newest' | 'oldest')."""
    if order_by is None or order_by == '':
        if sort not in SORT_TO_ORDER_BY:
            raise InvalidControl(sort)
        return SORT_TO_ORDER_BY[sort]
    if order_by not in ORDER_BY:
        raise InvalidControl(order_by)
    return order_by


def order_by_sql(key: Any, col: dict) -> str:
    """The fixed ORDER BY clause of a sort key. Nothing the caller gives reaches it: an unknown key is refused."""
    if key not in ORDER_BY:
        raise InvalidControl(key)
    name, date, time = col['name'], col['posting_date'], col['posting_time']

    def posting(direction: str) -> str:
        return f'{date} {direction}, {time} {direction}, {name} {direction}'

    if key == 'posting_desc':
        return posting('desc')
    if key == 'posting_asc':
        return posting('asc')
    if key == 'amount_desc':
        return f'{col["grand_total"]} desc, {name} desc'
    if key == 'amount_asc':
        return f'{col["grand_total"]} asc, {name} asc'
    # deadline: pending simplified invoices first, the oldest issue (nearest the 24 hour limit) first; then the rest,
    # newest first
    pending = _pending_simplified()
    return f'case when {pending} then 0 else 1 end, case when {pending} then {col["issued_at"]} end asc, ' + posting(
        'desc'
    )


def _pending_simplified() -> str:
    for status in rules.PENDING_STATUSES:
        # Our own constants, written into the SQL; none may ever carry a quote
        if not status.replace(' ', '').isalpha():
            raise ValueError(status)
    statuses = ', '.join(f"'{s}'" for s in rules.PENDING_STATUSES)
    return f"(siaf.docstatus = 0 and siaf.integration_status in ({statuses}) and siaf.invoice_type_transaction like '02%%')"
