"""ZATCA's clock: every time this app sends ZATCA or prints in a ZATCA QR is Saudi time, Asia/Riyadh (owner
D-20261208-1: «make it saudi time for saudi customers»).

A posting date and time are the site's local time (System Settings' time zone; Frappe's now_datetime). ZATCA reads
them in one zone only:

* XML Implementation Standard v1.2 (19 May 2023), sec. 13.3.1, BR-KSA-70: «The invoice must contain an Invoice
  issue times (KSA-25) This value will be in the format: hh:mm:ss for time expressed in AST or hh:mm:ssZ for time
  expressed in UTC.» An IssueTime without «Z» is AST, Riyadh time.
* QR tag 3 is built from IssueDate and IssueTime (E-invoicing Detailed Technical Guidelines v2, tag table) and must
  agree with them (Fatoora's warning invoiceTimeStamp_QRCODE_INVALID, «Time on QR Code does not match with Invoice
  Issue Time (KSA-25)»); ZATCA on its developer forum, 11 Dec 2024: «no you should not add the 'Z' when using local
  timestamp in QR Barcode». ZATCA's phone app shows tag 3's clock as written, without converting a «Z» time to
  UTC+3: a Phase 1 QR written in UTC showed a 02:12 Riyadh sale as 23:12 the day before.

So the moment the site recorded is converted from the site's zone to Asia/Riyadh once, here, and IssueDate,
IssueTime and the Phase 1 QR's tag 3 are all written from it, without «Z». On a site whose zone is Asia/Riyadh (every
Saudi site, enforced by zerone_tenant) the conversion changes nothing; on a site left on another zone the documents
still carry the right Saudi moment.

Nothing of Frappe is imported at module level: tests/test_zerone_zatca_clock.py runs this file without a site.
"""

import datetime
from zoneinfo import ZoneInfo

ZATCA_ZONE = 'Asia/Riyadh'


def _date(value) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.date.fromisoformat(str(value).strip()[:10])


def _time(value) -> datetime.time:
    """A posting time as Frappe stores or hands it: a timedelta (MariaDB TIME), a time, or «H:M:S[.ffffff]» text."""
    if value is None or value == '':
        return datetime.time(0, 0, 0)
    if isinstance(value, datetime.timedelta):
        seconds = int(value.total_seconds()) % 86400
        return datetime.time(seconds // 3600, (seconds % 3600) // 60, seconds % 60)
    if isinstance(value, datetime.datetime):
        return value.time().replace(microsecond=0)
    if isinstance(value, datetime.time):
        return value.replace(microsecond=0)
    parts = str(value).strip().split(':')
    hours, minutes = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    seconds = int(float(parts[2])) if len(parts) > 2 and parts[2] else 0
    return datetime.time(hours, minutes, seconds)


def saudi_moment(posting_date, posting_time, site_zone: str | None) -> datetime.datetime:
    """The site's recorded local moment as a naive Asia/Riyadh datetime (seconds, no microseconds).

    ``site_zone``: System Settings' time zone; empty or Asia/Riyadh means the moment already is Saudi time. An
    unknown zone name raises (ZoneInfoNotFoundError): a ZATCA document is never written with a guessed time."""
    local = datetime.datetime.combine(_date(posting_date), _time(posting_time))
    if not site_zone or site_zone == ZATCA_ZONE:
        return local
    aware = local.replace(tzinfo=ZoneInfo(site_zone))
    return aware.astimezone(ZoneInfo(ZATCA_ZONE)).replace(tzinfo=None)


def issue_date_time(posting_date, posting_time, site_zone: str | None) -> tuple[str, str]:
    """(IssueDate «YYYY-MM-DD», IssueTime «hh:mm:ss», AST) for a posting date and time of the site."""
    moment = saudi_moment(posting_date, posting_time, site_zone)
    return moment.strftime('%Y-%m-%d'), moment.strftime('%H:%M:%S')


def qr_timestamp(posting_date, posting_time, site_zone: str | None) -> str:
    """QR tag 3: IssueDate «T» IssueTime, Saudi time, no «Z»."""
    date, time = issue_date_time(posting_date, posting_time, site_zone)
    return f'{date}T{time}'


def site_zone() -> str | None:
    """The site's zone (System Settings), read through Frappe."""
    from frappe.utils.data import get_system_timezone

    return get_system_timezone()
