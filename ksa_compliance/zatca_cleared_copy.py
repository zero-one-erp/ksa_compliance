"""ZATCA's cleared copy of a standard (B2B) invoice (ZR-960).

When ZATCA clears a standard invoice it answers with `clearedInvoice`: the invoice as cleared, with ZATCA's stamp and
QR, base64 encoded. That copy, not the XML signed here, is the invoice in law: the buyer gets it, its QR is the one
printed, and the PDF/A-3 embeds it. Sales Invoice Additional Fields keeps it once, as received, with its SHA-256
fingerprint (`cleared_xml`, `cleared_xml_sha256`, `cleared_copy`).

A copy is kept only when it is a UBL invoice whose UUID is the one sent, so another invoice's answer is never kept.
ZATCA answers Duplicate (208/409) when an earlier send reached it, usually after its answer was lost; the copy is
then looked for in that record's earlier answers, and the record is marked missing when none has it.

Standard library only, so it is tested without a site (tests/test_zerone_cleared_copy.py)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from typing import Iterable, Optional
from xml.etree import ElementTree

CBC = 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2'
CAC = 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2'
ROOTS = ('Invoice', 'CreditNote', 'DebitNote')

# The values of Sales Invoice Additional Fields.cleared_copy (blank: not a cleared standard invoice)
KEPT = 'Cleared copy kept'
MISSING = 'Cleared copy missing'

# The integration statuses that mean ZATCA cleared the standard invoice, now or on an earlier send (Duplicate)
CLEARED_STATUSES = ('Accepted', 'Accepted with warnings', 'Duplicate')

# A cleared invoice is a few hundred kilobytes at most; anything far bigger is not one
MAX_BYTES = 10 * 1024 * 1024

# Why an answer gave no copy that can be kept (the Error Log's reason; its Arabic is in translations/ar.csv)
NO_COPY = "ZATCA's answer has no cleared copy"
UNREADABLE = 'The cleared copy cannot be read'
NOT_AN_INVOICE = 'The cleared copy is not an invoice XML'
OTHER_INVOICE = 'The cleared copy is of another invoice (its UUID differs)'
REASONS = (NO_COPY, UNREADABLE, NOT_AN_INVOICE, OTHER_INVOICE)


def decode(encoded: Optional[str], expected_uuid: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """ZATCA's `clearedInvoice` as XML text, kept byte for byte as ZATCA sent it: (xml, None), or (None, reason)."""
    if not encoded or not isinstance(encoded, str):
        return None, NO_COPY
    try:
        raw = base64.b64decode(''.join(encoded.split()), validate=True)
        text = raw.decode('utf-8')
    except (binascii.Error, ValueError):
        return None, UNREADABLE
    if not raw or len(raw) > MAX_BYTES:
        return None, UNREADABLE
    # A UBL invoice has no document type; refusing one keeps entity expansion out of the parser
    if b'<!DOCTYPE' in raw or b'<!ENTITY' in raw:
        return None, NOT_AN_INVOICE
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        return None, NOT_AN_INVOICE
    if root.tag.rsplit('}', 1)[-1] not in ROOTS:
        return None, NOT_AN_INVOICE
    uuid = (root.findtext(f'{{{CBC}}}UUID') or '').strip()
    if not expected_uuid or uuid != expected_uuid.strip():
        return None, OTHER_INVOICE
    return text, None


def copy_from_answer(answer: Optional[str], expected_uuid: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """The cleared copy in one ZATCA answer (its raw JSON text, as the integration log keeps it)."""
    try:
        data = json.loads(answer or '')
    except (TypeError, ValueError):
        return None, NO_COPY
    if not isinstance(data, dict):
        return None, NO_COPY
    return decode(data.get('clearedInvoice'), expected_uuid)


def first_copy(answers: Iterable[Optional[str]], expected_uuid: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """The first answer, in the order given (newest first), that has a copy that can be kept; else the newest
    answer's reason."""
    first_reason = None
    for answer in answers:
        xml, reason = copy_from_answer(answer, expected_uuid)
        if xml is not None:
            return xml, None
        first_reason = first_reason or reason
    return None, first_reason or NO_COPY


def fingerprint(xml: str) -> str:
    """SHA-256 of the kept copy, hex: written with it, checked whenever it is used."""
    return hashlib.sha256(xml.encode('utf-8')).hexdigest()


def matches(xml: Optional[str], expected: Optional[str]) -> bool:
    """Whether a kept copy is still the one received: its fingerprint is the one stored with it."""
    if not xml or not expected:
        return False
    return hmac.compare_digest(fingerprint(xml), expected.strip().lower())


def qr_from_xml(xml: Optional[str]) -> Optional[str]:
    """The QR an invoice XML carries (AdditionalDocumentReference «QR», its embedded base64 TLV), or None."""
    if not xml:
        return None
    try:
        root = ElementTree.fromstring(xml.encode('utf-8'))
    except ElementTree.ParseError:
        return None
    for reference in root.iter(f'{{{CAC}}}AdditionalDocumentReference'):
        if (reference.findtext(f'{{{CBC}}}ID') or '').strip() != 'QR':
            continue
        value = reference.findtext(f'{{{CAC}}}Attachment/{{{CBC}}}EmbeddedDocumentBinaryObject') or ''
        return value.strip() or None
    return None
