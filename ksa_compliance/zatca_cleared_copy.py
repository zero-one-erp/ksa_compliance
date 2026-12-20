"""ZATCA's cleared copy of a standard (B2B) invoice (ZR-960).

When ZATCA clears a standard invoice it answers with `clearedInvoice`: the invoice as cleared, with ZATCA's stamp and
QR, base64 encoded. That copy, not the XML signed here, is the invoice in law: the buyer gets it, its QR is the one
printed, and the PDF/A-3 embeds it. Sales Invoice Additional Fields keeps it once, as received, with its SHA-256
fingerprint (`cleared_xml`, `cleared_xml_sha256`, `cleared_copy`).

A copy is kept only when it is a UBL invoice whose UUID and invoice number (cbc:ID) are those of the XML that was sent,
so another invoice's answer is never kept. ZATCA answers Duplicate (208/409) when an earlier send reached it, usually
after its answer was lost; the copy is then looked for in that record's earlier answers, and the record is marked
missing when none has it.

Every XML here is read by one parser (`parse`): UTF-8 only, and a document type or an entity declaration is refused by
the parser itself, so no entity is ever expanded, whatever the bytes claim to be.

Standard library only, so it is tested without a site (tests/test_zerone_cleared_copy.py)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from typing import Iterable, Optional
from xml.etree import ElementTree
from xml.parsers import expat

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
OTHER_INVOICE_ID = 'The cleared copy is of another invoice (its invoice number differs)'
REASONS = (NO_COPY, UNREADABLE, NOT_AN_INVOICE, OTHER_INVOICE, OTHER_INVOICE_ID)

# The encoding an XML declaration names, if any
_DECLARED_ENCODING = re.compile(rb'^(?:\xef\xbb\xbf)?<\?xml[^>]*?\bencoding\s*=\s*["\']([^"\']*)["\']')


class _Refused(Exception):
    """A document type or an entity declaration: never read."""


def _refuse(*_args) -> None:
    raise _Refused()


def _expanded(name: str) -> str:
    """expat's «namespace name» (the separator below) as ElementTree's «{namespace}name»."""
    namespace, separator, local = name.rpartition(' ')
    return f'{{{namespace}}}{local}' if separator else name


def parse(raw: bytes) -> Optional[ElementTree.Element]:
    """The root element of an XML document given as UTF-8 bytes, or None. Refused: other encodings (a NUL byte, a
    declaration naming one, bytes that are not UTF-8), a document type, an entity declaration (so no entity is ever
    expanded), and anything expat cannot read."""
    if not raw or len(raw) > MAX_BYTES or b'\x00' in raw:
        return None
    try:
        raw.decode('utf-8')
    except UnicodeDecodeError:
        return None
    declared = _DECLARED_ENCODING.match(raw)
    if declared and declared.group(1).strip().lower() not in (b'utf-8', b'utf8'):
        return None

    builder = ElementTree.TreeBuilder()
    # The encoding given here overrides whatever the document says; ' ' separates namespace and name
    parser = expat.ParserCreate('UTF-8', ' ')
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.UnparsedEntityDeclHandler = _refuse
    parser.ExternalEntityRefHandler = _refuse
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartElementHandler = lambda name, attributes: builder.start(
        _expanded(name), {_expanded(key): value for key, value in attributes.items()}
    )
    parser.EndElementHandler = lambda name: builder.end(_expanded(name))
    parser.CharacterDataHandler = builder.data
    try:
        parser.Parse(raw, True)
        return builder.close()
    except (_Refused, expat.ExpatError, AssertionError):
        return None


def _child_text(element: ElementTree.Element, name: str) -> str:
    return (element.findtext(f'{{{CBC}}}{name}') or '').strip()


def invoice_id(xml: Optional[str]) -> Optional[str]:
    """The invoice number (the root's cbc:ID) of an invoice XML, or None."""
    root = parse(xml.encode('utf-8')) if xml else None
    if root is None:
        return None
    return _child_text(root, 'ID') or None


def check(raw: bytes, expected_uuid: Optional[str], expected_id: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Bytes that are the cleared copy of this invoice, as text: (xml, None), or (None, reason). Its root must be a
    UBL invoice whose cbc:UUID and cbc:ID are the ones sent; an unknown UUID or ID never matches."""
    root = parse(raw)
    if root is None or root.tag.rsplit('}', 1)[-1] not in ROOTS:
        return None, NOT_AN_INVOICE
    if not expected_uuid or _child_text(root, 'UUID') != expected_uuid.strip():
        return None, OTHER_INVOICE
    if not expected_id or _child_text(root, 'ID') != expected_id.strip():
        return None, OTHER_INVOICE_ID
    return raw.decode('utf-8'), None


def decode(
    encoded: Optional[str], expected_uuid: Optional[str], expected_id: Optional[str]
) -> tuple[Optional[str], Optional[str]]:
    """ZATCA's `clearedInvoice` as XML text, kept byte for byte as ZATCA sent it: (xml, None), or (None, reason)."""
    if not encoded or not isinstance(encoded, str):
        return None, NO_COPY
    try:
        raw = base64.b64decode(''.join(encoded.split()), validate=True)
    except (binascii.Error, ValueError):
        return None, UNREADABLE
    if not raw or len(raw) > MAX_BYTES:
        return None, UNREADABLE
    try:
        raw.decode('utf-8')
    except UnicodeDecodeError:
        return None, UNREADABLE
    return check(raw, expected_uuid, expected_id)


def copy_from_answer(
    answer: Optional[str], expected_uuid: Optional[str], expected_id: Optional[str]
) -> tuple[Optional[str], Optional[str]]:
    """The cleared copy in one ZATCA answer (its raw JSON text, as the integration log keeps it)."""
    try:
        data = json.loads(answer or '')
    except (TypeError, ValueError):
        return None, NO_COPY
    if not isinstance(data, dict):
        return None, NO_COPY
    return decode(data.get('clearedInvoice'), expected_uuid, expected_id)


def first_copy(
    answers: Iterable[Optional[str]], expected_uuid: Optional[str], expected_id: Optional[str]
) -> tuple[Optional[str], Optional[str]]:
    """The first answer, in the order given (newest first), that has a copy that can be kept; else the newest
    answer's reason."""
    first_reason = None
    for answer in answers:
        xml, reason = copy_from_answer(answer, expected_uuid, expected_id)
        if xml is not None:
            return xml, None
        first_reason = first_reason or reason
    return None, first_reason or NO_COPY


def fingerprint(xml: str) -> str:
    """SHA-256 of the kept copy, hex: written with it, checked whenever it is used."""
    return hashlib.sha256(xml.encode('utf-8')).hexdigest()


def matches(xml: Optional[str], expected: Optional[str]) -> bool:
    """Whether a kept copy is still the one received: its fingerprint is the one stored with it. Compared as bytes, so
    any stored value fails closed instead of raising."""
    if not xml or not expected or not isinstance(xml, str) or not isinstance(expected, str):
        return False
    return hmac.compare_digest(fingerprint(xml).encode('ascii'), expected.strip().lower().encode('utf-8'))


def qr_from_xml(xml: Optional[str]) -> Optional[str]:
    """The QR an invoice XML carries (AdditionalDocumentReference «QR», its embedded base64 TLV), or None."""
    root = parse(xml.encode('utf-8')) if xml else None
    if root is None:
        return None
    for reference in root.iter(f'{{{CAC}}}AdditionalDocumentReference'):
        if _child_text(reference, 'ID') != 'QR':
            continue
        value = reference.findtext(f'{{{CAC}}}Attachment/{{{CBC}}}EmbeddedDocumentBinaryObject') or ''
        return value.strip() or None
    return None
