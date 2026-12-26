"""What logs may hold of documents and answers (ZR-2713, ZR-2714, ZR-2715).

An invoice XML or a raw ZATCA answer (whose clearedInvoice is the whole invoice) never goes into the ksa log file or an
Error Log: a log keeps its size and SHA-256, so the stored copy can still be matched, and of an answer what tells one
failure from another (its status and ZATCA's codes and messages). Long tool output is capped.

Standard library only, so it is tested without a site (tests/test_zerone_log_safety.py)."""

from __future__ import annotations

import hashlib
import json
from typing import Optional

MAX_TEXT = 2000
MAX_MESSAGES = 20


def text_summary(text: Optional[str | bytes]) -> str:
    """Size and SHA-256 of a text kept elsewhere (an XML, an answer), never the text."""
    if not text:
        return '0 characters'
    raw = text.encode('utf-8') if isinstance(text, str) else text
    return f'{len(text)} characters, SHA-256 {hashlib.sha256(raw).hexdigest()}'


def _messages(items) -> list[str]:
    found = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            found.append(f'{item.get("code", "")}: {item.get("message", "")}'.strip(': '))
        elif isinstance(item, str):
            found.append(item)
    return [capped(message, 300) for message in found[:MAX_MESSAGES]]


def answer_summary(answer: Optional[str]) -> str:
    """Of a raw ZATCA answer: its size and SHA-256, its status, and ZATCA's error and warning codes and messages; never
    its clearedInvoice or any other field."""
    summary = text_summary(answer)
    try:
        data = json.loads(answer or '')
    except (TypeError, ValueError):
        return summary
    if not isinstance(data, dict):
        return summary
    results = data.get('validationResults') if isinstance(data.get('validationResults'), dict) else {}
    status = data.get('clearanceStatus') or data.get('reportingStatus') or data.get('status') or results.get('status')
    errors = _messages(results.get('errorMessages')) or _messages(data.get('errors'))
    warnings = _messages(results.get('warningMessages')) or _messages(data.get('warnings'))
    parts = [summary]
    if isinstance(status, str):
        parts.append(f'status {capped(status, 40)}')
    if errors:
        parts.append('errors: ' + '; '.join(errors))
    if warnings:
        parts.append('warnings: ' + '; '.join(warnings))
    return ' | '.join(parts)


def capped(text: Optional[str], limit: int = MAX_TEXT) -> str:
    """A text for a log line, cut to `limit` characters with the number cut said."""
    text = '' if text is None else str(text)
    if len(text) <= limit:
        return text
    return f'{text[:limit]}... ({len(text) - limit} more characters not logged)'
