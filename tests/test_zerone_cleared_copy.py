"""ZR-960: ZATCA's cleared copy of a standard (B2B) invoice. ksa_compliance/zatca_cleared_copy.py run without a site
(which answer's copy is kept, its fingerprint, its QR), and the wiring read from the source: the fields, the patch, and
an Arabic row for every new text. The site test is ksa_compliance/test_zerone_cleared_copy.py."""

import ast
import base64
import csv
import importlib.util
import json
import re
from pathlib import Path
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'
_spec = importlib.util.spec_from_file_location('zatca_cleared_copy', PACKAGE / 'zatca_cleared_copy.py')
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)

DOCTYPE = PACKAGE / 'ksa_compliance' / 'doctype' / 'sales_invoice_additional_fields'
UUID = '3cf5ee18-ee25-44ea-a444-2c37ba7f28be'
QR = 'WkFUQ0EtU1RBTVBFRA=='


def _xml(uuid=UUID, qr=QR, root='Invoice'):
    reference = (
        '<cac:AdditionalDocumentReference><cbc:ID>QR</cbc:ID><cac:Attachment>'
        f'<cbc:EmbeddedDocumentBinaryObject mimeCode="text/plain">{qr}</cbc:EmbeddedDocumentBinaryObject>'
        '</cac:Attachment></cac:AdditionalDocumentReference>'
        if qr
        else ''
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><{root} xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
        f'xmlns:cac="{cc.CAC}" xmlns:cbc="{cc.CBC}"><cbc:ID>INV-1</cbc:ID><cbc:UUID>{uuid}</cbc:UUID>'
        '<cac:AdditionalDocumentReference><cbc:ID>ICV</cbc:ID><cbc:UUID>7</cbc:UUID></cac:AdditionalDocumentReference>'
        f'{reference}</{root}>'
    )


def _doctype_fields():
    data = json.loads((DOCTYPE / 'sales_invoice_additional_fields.json').read_text(encoding='utf-8'))
    return data, {field['fieldname']: field for field in data['fields']}


def _b64(text):
    return base64.b64encode(text.encode('utf-8')).decode()


class Decode(unittest.TestCase):
    def test_zatcas_copy_of_this_invoice_is_kept_as_received(self):
        self.assertEqual(cc.decode(_b64(_xml()), UUID), (_xml(), None))

    def test_line_breaks_in_the_base64_are_read(self):
        encoded = _b64(_xml())
        wrapped = '\n'.join(encoded[i : i + 76] for i in range(0, len(encoded), 76))
        self.assertEqual(cc.decode(wrapped, UUID), (_xml(), None))

    def test_a_copy_of_another_invoice_is_refused(self):
        self.assertEqual(cc.decode(_b64(_xml(uuid='other')), UUID), (None, cc.OTHER_INVOICE))
        self.assertEqual(cc.decode(_b64(_xml()), ''), (None, cc.OTHER_INVOICE))
        self.assertEqual(cc.decode(_b64(_xml()), None), (None, cc.OTHER_INVOICE))

    def test_what_is_not_an_invoice_is_refused(self):
        self.assertEqual(cc.decode(None, UUID), (None, cc.NO_COPY))
        self.assertEqual(cc.decode('', UUID), (None, cc.NO_COPY))
        self.assertEqual(cc.decode('not base64 at all!', UUID), (None, cc.UNREADABLE))
        self.assertEqual(cc.decode(base64.b64encode(b'\xff\xfe').decode(), UUID), (None, cc.UNREADABLE))
        self.assertEqual(cc.decode(_b64('<Invoice'), UUID), (None, cc.NOT_AN_INVOICE))
        self.assertEqual(cc.decode(_b64(_xml(root='Order')), UUID), (None, cc.NOT_AN_INVOICE))
        entity = '<!DOCTYPE Invoice [<!ENTITY x "x">]>' + _xml().split('?>', 1)[1]
        self.assertEqual(cc.decode(_b64(entity), UUID), (None, cc.NOT_AN_INVOICE))

    def test_notes_are_kept_too(self):
        for root in ('CreditNote', 'DebitNote'):
            self.assertEqual(cc.decode(_b64(_xml(root=root)), UUID)[1], None, root)


class Answers(unittest.TestCase):
    def test_the_copy_is_read_from_zatcas_raw_answer(self):
        answer = json.dumps({'clearanceStatus': 'CLEARED', 'clearedInvoice': _b64(_xml())})
        self.assertEqual(cc.copy_from_answer(answer, UUID), (_xml(), None))

    def test_an_answer_without_a_copy_says_so(self):
        for answer in (None, '', 'not json', '[]', '{"clearanceStatus": "NOT_CLEARED"}'):
            self.assertEqual(cc.copy_from_answer(answer, UUID), (None, cc.NO_COPY), answer)

    def test_the_newest_answer_with_a_copy_is_taken(self):
        newer = _xml(qr='TkVXRVI=')
        answers = [
            '{"clearanceStatus": "NOT_CLEARED"}',  # the Duplicate
            json.dumps({'clearedInvoice': _b64(_xml(uuid='other'))}),
            json.dumps({'clearedInvoice': _b64(newer)}),
            json.dumps({'clearedInvoice': _b64(_xml())}),
        ]
        self.assertEqual(cc.first_copy(answers, UUID), (newer, None))

    def test_no_answer_with_a_copy_gives_the_newest_reason(self):
        answers = [json.dumps({'clearedInvoice': _b64(_xml(uuid='other'))}), '{}']
        self.assertEqual(cc.first_copy(answers, UUID), (None, cc.OTHER_INVOICE))
        self.assertEqual(cc.first_copy([], UUID), (None, cc.NO_COPY))


class FingerprintAndQr(unittest.TestCase):
    def test_a_changed_copy_no_longer_matches(self):
        stored = cc.fingerprint(_xml())
        self.assertEqual(len(stored), 64)
        self.assertTrue(cc.matches(_xml(), stored))
        self.assertTrue(cc.matches(_xml(), stored.upper()))
        self.assertFalse(cc.matches(_xml(qr='Rk9SR0VE'), stored))
        self.assertFalse(cc.matches(_xml(), None))
        self.assertFalse(cc.matches(None, stored))

    def test_the_qr_is_read_from_the_copy(self):
        self.assertEqual(cc.qr_from_xml(_xml()), QR)
        self.assertIsNone(cc.qr_from_xml(_xml(qr='')))
        self.assertIsNone(cc.qr_from_xml('<Invoice'))
        self.assertIsNone(cc.qr_from_xml(None))


class Wiring(unittest.TestCase):
    def test_the_copy_is_stored_on_the_invoices_record_read_only_and_never_copied(self):
        data, fields = _doctype_fields()
        for name in ('cleared_copy', 'cleared_xml', 'cleared_xml_sha256'):
            self.assertIn(name, data['field_order'])
            self.assertEqual((fields[name].get('read_only'), fields[name].get('no_copy')), (1, 1), name)
            self.assertFalse(fields[name].get('allow_on_submit'), name)
        self.assertEqual(fields['cleared_copy']['options'].split('\n'), ['', cc.KEPT, cc.MISSING])
        self.assertEqual(fields['cleared_xml']['fieldtype'], 'Long Text')

    def test_the_backfill_patch_runs_on_migrate(self):
        patches = (PACKAGE / 'patches.txt').read_text(encoding='utf-8')
        self.assertIn('ksa_compliance.patches._2026_12_20_keep_cleared_copies', patches.split('[post_model_sync]')[1])

    def test_the_print_and_the_downloads_read_the_legal_copy(self):
        source = (DOCTYPE / 'sales_invoice_additional_fields.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        functions = {node.name: ast.get_source_segment(source, node) for node in ast.walk(tree)
                     if isinstance(node, ast.FunctionDef)}
        self.assertIn('self.legal_qr_code', functions['qr_image_src'])
        for name in ('download_xml', 'download_zatca_pdf'):
            self.assertIn('_legal_xml_or_throw(siaf)', functions[name], name)
            self.assertNotIn('get_signed_xml()', functions[name], name)
        self.assertIn("invoice_type == 'Standard'", functions['_send_xml_via_api'])
        self.assertIn('_keep_cleared_copy(', functions['_send_xml_via_api'])


class Arabic(unittest.TestCase):
    """Every text this change shows (field labels and options, the Error Log, refusals, the form's note) has an
    Arabic row in ksa's ar.csv that is not the English text."""

    def _arabic(self):
        with open(PACKAGE / 'translations' / 'ar.csv', encoding='utf-8') as f:
            return {row[0]: row[1] for row in csv.reader(f) if len(row) >= 2}

    def _texts(self):
        _data, fields = _doctype_fields()
        for name in ('cleared_copy', 'cleared_xml', 'cleared_xml_sha256'):
            yield fields[name]['label']
            if fields[name].get('description'):
                yield fields[name]['description']
        yield from (cc.KEPT, cc.MISSING, *cc.REASONS)
        source = (DOCTYPE / 'sales_invoice_additional_fields.py').read_text(encoding='utf-8')
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'ft' and node.args:
                text = node.args[0]
                if isinstance(text, ast.Constant) and 'leared' in text.value:
                    yield text.value
        script = (DOCTYPE / 'sales_invoice_additional_fields.js').read_text(encoding='utf-8')
        yield from (m for m in re.findall(r'__\("((?:[^"\\]|\\.)*)"', script) if 'cleared copy' in m)

    def test_every_new_text_has_arabic(self):
        arabic = self._arabic()
        texts = list(self._texts())
        self.assertGreaterEqual(len(texts), 14)
        for text in texts:
            with self.subTest(text=text):
                self.assertIn(text, arabic)
                self.assertNotEqual(arabic[text], text)
                self.assertRegex(arabic[text], '[؀-ۿ]')
                self.assertNotRegex(arabic[text], '[٠-٩۰-۹]')  # Western digits only


if __name__ == '__main__':
    unittest.main()
