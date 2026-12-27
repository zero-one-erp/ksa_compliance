"""D-20261224-904: a delivery or a service charge of the taxes table, as the Phase 2 XML declares it and as the app's
own two papers print it, and the submission that it stops where it has no VAT.

Real ERPNext documents on an invented Saudi company, rolled back. Nothing is signed or sent.
"""

import copy
import json
import re
import unittest
import xml.etree.ElementTree as ElementTree
from unittest import mock

import frappe

from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields import (
    sales_invoice_additional_fields as siaf_module,
)
from ksa_compliance.output_models import charges as document_charges
from ksa_compliance.test_zerone_return_reason import FIRST_HASH, REASON, BillCase
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

NS = {
    kind: f'urn:oasis:names:specification:ubl:schema:xsd:Common{name}Components-2'
    for kind, name in (('cac', 'Aggregate'), ('cbc', 'Basic'))
}
DELIVERY = {'charge_type': 'Actual', 'description': 'رسوم توصيل', 'tax_amount': 10}
SERVICE = {'charge_type': 'On Net Total', 'description': 'رسوم خدمة 10%', 'rate': 10}
REBATE = {'charge_type': 'Actual', 'description': 'خصم ولاء', 'tax_amount': -5}


SHOP = BillCase()


def setUpModule():
    """One company for all of these tests: making one takes a minute. Each test takes back what it adds to it."""
    unittest.addModuleCleanup(SHOP.doCleanups)
    SHOP.setUp()
    parent = frappe.db.get_value(
        'Account', frappe.db.get_value('Company', SHOP.company, 'default_income_account'), 'parent_account'
    )
    # An account for each charge: ERPNext reads one rate for an account (get_item_tax_map)
    SHOP.accounts = {
        charge['description']: SHOP.new(
            doctype='Account',
            account_name=charge['description'],
            company=SHOP.company,
            parent_account=parent,
            account_currency='SAR',
        ).name
        for charge in (DELIVERY, SERVICE, REBATE)
    }


class Signed(Exception):
    """The invoice got as far as its signature."""


class ChargeCase(BillCase):
    FOOD = [('food', 1, 32), ('drink', 2, 12)]
    DISH = [('deposit', 1, 50)]

    def setUp(self):
        ZeroneSiteTestCase.setUp(self)
        for name in ('company', 'category', 'tax', 'price_list', 'customer', 'items', 'accounts'):
            setattr(self, name, getattr(SHOP, name))
        self.settings = copy.deepcopy(SHOP.settings)

    def charged(self, rows, *charges, taxed=True, discount=0, **values):
        """A draft with charges in its taxes table: above a VAT that stands on them too, or below one on the goods."""
        doc = self.draft(rows, **values)
        vat = {
            field: doc.taxes[0].get(field)
            for field in ('account_head', 'description', 'rate', 'included_in_print_rate')
        }
        charges = [{'account_head': self.accounts[charge['description']], **charge} for charge in charges]
        over = {**vat, 'charge_type': 'On Previous Row Total', 'row_id': len(charges)}
        doc.set('taxes', [*charges, over] if taxed else [{**vat, 'charge_type': 'On Net Total'}, *charges])
        doc.discount_amount = discount
        doc.save(ignore_permissions=True)
        return doc

    def zatca(self):
        """The company sends to ZATCA: a submission makes the XML, and stops at the signature."""
        self.settings.enable_zatca_integration = 1
        self.settings.db_insert()
        counting = frappe.new_doc('ZATCA Invoice Counting Settings')
        counting.update(
            {
                'name': self.settings.name,
                'business_settings_reference': self.settings.name,
                'invoice_counter': 0,
                'previous_invoice_hash': FIRST_HASH,
            }
        )
        counting.db_insert()
        # The sandbox key is written under the site's zatca-files, which a test site does not have; nothing signs here
        key = mock.patch.object(siaf_module.ZATCABusinessSettings, 'private_key_path', '/dev/null')
        key.start()
        self.addCleanup(key.stop)
        for target, name, value in (
            (siaf_module.ZATCABusinessSettings, 'for_invoice', {'return_value': self.settings}),
            (siaf_module.cli, 'sign_invoice', {'side_effect': Signed}),
        ):
            patcher = mock.patch.object(target, name, **value)
            self.addCleanup(patcher.stop)
            yield patcher.start()

    def record(self, doc, xml, **values):
        """The invoice's ZATCA record, with the XML that it signed."""
        record = frappe.new_doc('Sales Invoice Additional Fields')
        record.update(
            {
                'name': frappe.generate_hash(),
                'sales_invoice': doc.name,
                'invoice_doctype': doc.doctype,
                'invoice_xml': xml,
                'is_latest': 1,
                'docstatus': 1,
                **values,
            }
        )
        record.db_insert()

    def figures(self, name, doc):
        """What the XML states, once the sums of ZATCA's standard hold on it."""
        root = ElementTree.fromstring(self.xml(doc).encode())

        def number(node, path):
            found = node.find(path, NS)
            return round(float(found.text), 2) if found is not None else 0.0

        def category(node, path):
            return node.find(f'{path}/cbc:ID', NS).text.strip(), float(node.find(f'{path}/cbc:Percent', NS).text)

        def text(node, path):
            return node.find(path, NS).text.strip()

        charges, allowances = [], []
        for entry in root.findall('cac:AllowanceCharge', NS):
            row = (number(entry, 'cbc:Amount'), category(entry, 'cac:TaxCategory'))
            if text(entry, 'cbc:ChargeIndicator') == 'true':
                charges.append(
                    (text(entry, 'cbc:AllowanceChargeReasonCode'), text(entry, 'cbc:AllowanceChargeReason'), *row)
                )
            else:
                allowances.append(row)
        totals = root.find('cac:LegalMonetaryTotal', NS)
        total = {
            tag: number(totals, f'cbc:{tag}')
            for tag in (
                'LineExtensionAmount',
                'TaxExclusiveAmount',
                'TaxInclusiveAmount',
                'AllowanceTotalAmount',
                'ChargeTotalAmount',
                'PayableRoundingAmount',
                'PayableAmount',
            )
        }
        vat = [number(node, 'cbc:TaxAmount') for node in root.findall('cac:TaxTotal', NS)]
        subtotals = {
            category(node, 'cac:TaxCategory'): (number(node, 'cbc:TaxableAmount'), number(node, 'cbc:TaxAmount'))
            for node in root.findall('cac:TaxTotal/cac:TaxSubtotal', NS)
        }
        lines = [
            (number(node, 'cbc:LineExtensionAmount'), category(node, 'cac:Item/cac:ClassifiedTaxCategory'))
            for node in root.findall('cac:InvoiceLine', NS)
        ]

        def of(rows, kind=None):
            return round(sum(row[-2] for row in rows if kind in (None, row[-1])), 2)

        with self.subTest(bill=name):
            self.assertEqual(total['LineExtensionAmount'], of(lines), 'BR-CO-10')
            self.assertEqual(total['AllowanceTotalAmount'], of(allowances), 'BR-CO-11')
            self.assertEqual(total['ChargeTotalAmount'], of(charges), 'BR-CO-12')
            self.assertEqual(
                total['TaxExclusiveAmount'], round(of(lines) - of(allowances) + of(charges), 2), 'BR-CO-13'
            )
            self.assertEqual(vat, [round(sum(tax for _taxable, tax in subtotals.values()), 2)] * 2, 'BR-CO-14')
            self.assertEqual(total['TaxInclusiveAmount'], round(total['TaxExclusiveAmount'] + vat[0], 2), 'BR-CO-15')
            self.assertEqual(
                total['PayableAmount'],
                round(total['TaxInclusiveAmount'] + total['PayableRoundingAmount'], 2),
                'BR-CO-16',
            )
            for kind, (taxable, tax) in subtotals.items():
                self.assertEqual(
                    taxable, round(of(lines, kind) - of(allowances, kind) + of(charges, kind), 2), f'BR-{kind[0]}-08'
                )
                self.assertAlmostEqual(tax, taxable * kind[1] / 100, delta=0.011, msg=f'BR-{kind[0]}-09')
            self.assertEqual({kind for *_row, kind in lines + allowances + charges}, set(subtotals))
            self.assertEqual(
                total['PayableAmount'], round(abs(doc.rounded_total or doc.grand_total), 2), 'what the bill charges'
            )
        return frappe._dict(
            charges=charges, before_vat=total['TaxExclusiveAmount'], vat=vat[0], lines=lines, total=total
        )


class TestDeclared(ChargeCase):
    S = ('S', 15.0)
    #: name, rows, charges, VAT inside the prices, discount, rounded to whole riyals, the charges as the XML lists them
    BILLS = (
        ('delivery', ChargeCase.FOOD, [DELIVERY], 0, 0, False, [('DL', 'رسوم توصيل', 10.0, S)]),
        ('prices with VAT', ChargeCase.FOOD, [DELIVERY], 1, 0, False, [('DL', 'رسوم توصيل', 10.0, S)]),
        ('service', ChargeCase.FOOD, [SERVICE], 0, 0, False, [('ADR', 'رسوم خدمة 10%', 5.6, S)]),
        (
            'both',
            ChargeCase.FOOD,
            [SERVICE, DELIVERY],
            0,
            0,
            False,
            [('ADR', 'رسوم خدمة 10%', 5.6, S), ('DL', 'رسوم توصيل', 10.0, S)],
        ),
        ('discount', ChargeCase.FOOD, [DELIVERY], 0, 6, False, [('DL', 'رسوم توصيل', 10.0, S)]),
        # What the discount takes beyond the goods comes off the delivery's VAT too
        ('larger than the goods', [('food', 1, 10)], [DELIVERY], 0, 14, False, [('DL', 'رسوم توصيل', 10.0, S)]),
        ('riyals', ChargeCase.FOOD, [DELIVERY], 0, 0, True, [('DL', 'رسوم توصيل', 10.0, S)]),
        # 56.00 of food and a plate deposit of 50.00 outside the tax: ERPNext spreads the delivery over the two
        (
            'deposit',
            ChargeCase.FOOD + ChargeCase.DISH,
            [DELIVERY],
            0,
            0,
            False,
            [('DL', 'رسوم توصيل', 5.28, S), ('DL', 'رسوم توصيل', 4.72, ('O', 0.0))],
        ),
    )

    def test_a_taxed_charge_is_declared_and_the_sums_hold(self):
        for name, rows, charges, inc, discount, whole, listed in self.BILLS:
            sale = self.charged(rows, *charges, inc=inc, discount=discount, whole_riyals=whole)
            sale.submit()
            for part, doc in ((name, sale), (name + '-refund', self.give_back(sale, REASON))):
                found = self.figures(part, doc)
                with self.subTest(part):
                    self.assertEqual(found.charges, listed)
                    self.assertEqual(
                        {kind for _net, kind in found.lines} - {('O', 0.0)}, {self.S}, 'a line keeps its own VAT'
                    )

    def test_the_delivery_of_the_decision(self):
        found = self.figures('56 and 10', self.charged(self.FOOD, DELIVERY, inc=0))
        self.assertEqual((found.before_vat, found.vat, found.total['PayableAmount']), (66.0, 9.9, 75.9))

    def test_the_submission_signs_an_xml_that_declares_it(self):
        _settings, sign = self.zatca()
        with self.assertRaises(Signed):
            self.charged(self.FOOD, DELIVERY, inc=0).submit()
        signed = sign.call_args.args[2]
        self.assertRegex(
            signed, r'<cbc:ChargeIndicator>true</cbc:ChargeIndicator>\s*<cbc:AllowanceChargeReasonCode>DL<'
        )
        self.assertIn('<cbc:ChargeTotalAmount currencyID="SAR">10.0</cbc:ChargeTotalAmount>', signed)

    def test_a_template_that_holds_the_charge_keeps_its_vat_s_rate(self):
        template = frappe.get_doc('Sales Taxes and Charges Template', self.tax[0])
        vat = {field: template.taxes[0].get(field) for field in ('account_head', 'description', 'rate')}
        template.set(
            'taxes',
            [
                {'account_head': self.accounts[SERVICE['description']], **SERVICE},
                {**vat, 'charge_type': 'On Previous Row Total', 'row_id': 1},
            ],
        )
        template.save(ignore_permissions=True)
        doc = self.draft(self.FOOD, inc=0)
        self.assertEqual([row.charge_type for row in doc.taxes], ['On Net Total', 'On Previous Row Total'])
        self.assertEqual(self.figures('a restaurant', doc).charges, [('ADR', 'رسوم خدمة 10%', 5.6, self.S)])


class TestStopped(ChargeCase):
    def refusal(self, doc):
        for _patched in self.zatca():
            pass
        with self.assertRaises(frappe.ValidationError) as refused:
            doc.submit()
        self.assertFalse(frappe.db.exists('Sales Invoice Additional Fields', {'sales_invoice': doc.name}))
        return str(refused.exception)

    def test_a_charge_without_vat(self):
        said = self.refusal(self.charged(self.FOOD, DELIVERY, taxed=False, inc=0))
        self.assertIn('«رسوم توصيل»', said)
        self.assertIn('add it to the items as a service', said)
        self.assertEqual(frappe.message_log[-1].get('title'), 'Invoice not submitted')

    def test_a_row_that_takes_money_off(self):
        said = self.refusal(self.charged(self.FOOD, REBATE, taxed=False, inc=0))
        self.assertIn('«خصم ولاء»', said)
        self.assertRegex(said, r'takes \D*5\.00\D* off')

    def test_a_company_that_does_not_send_to_zatca_submits_it_as_before(self):
        doc = self.charged(self.FOOD, DELIVERY, taxed=False, inc=0)
        doc.submit()
        self.assertEqual(doc.docstatus, 1)

    def test_a_credit_note_of_a_sale_from_before_is_not_stopped(self):
        # Sold before this rule: the sale stated its delivery as VAT, and so does its note
        sale = self.charged(self.FOOD, DELIVERY, taxed=False, inc=0)
        sale.submit()
        _settings, sign = self.zatca()
        with self.assertRaises(Signed):
            self.give_back(sale, REASON).submit()
        self.assertIn('>18.4</cbc:TaxAmount>', sign.call_args.args[2])

    def test_a_refused_invoice_is_told_to_take_a_credit_note(self):
        # «Fix Rejection» makes the XML of a submitted invoice again
        doc = self.charged(self.FOOD, DELIVERY, taxed=False, inc=0)
        self.record(doc, '<Invoice/>', integration_status='Rejected')
        with self.assertRaises(frappe.ValidationError) as refused:
            self.xml(doc)
        self.assertIn('issue a credit note for it', str(refused.exception))


class TestThePapers(ChargeCase):
    """The app's own two Phase 2 papers, beside the QR of that XML."""

    def printed(self, doc):
        """(each paper's rates by line, its totals by name)."""
        details = frappe._dict(
            settings=self.settings,
            address=frappe._dict(),
            siaf=frappe._dict(invoice_type_transaction='0200000', qr_image_src='data:,'),
        )
        for paper in ('zatca_phase_2_print_format', 'zatca_phase_2_print_format___pos_invoice'):
            path = frappe.get_app_path('ksa_compliance', 'ksa_compliance', 'print_format', paper, f'{paper}.json')
            with open(path, encoding='utf-8') as file:
                html = frappe.render_template(
                    json.load(file)['html'], {'doc': doc, 'get_phase_2_print_format_details': lambda _doc: details}
                )
            rows = re.findall(
                r'<td>\s*<p>([^<]+)</p>\s*</td>\s*<td>\s*<p>[^<\d]*([\d.,]+)[^<\d]*</p>\s*</td>\s*</tr>', html
            )
            yield re.findall(r'>([\d.]+) %<', html), [(name.strip(), float(amount)) for name, amount in rows]

    def test_a_declared_charge_is_a_row_before_the_vat(self):
        sale = self.charged(self.FOOD, SERVICE, DELIVERY, inc=0)
        sale.submit()
        for doc in (sale, self.give_back(sale, REASON)):
            if doc.docstatus == 0:
                doc.submit()
            self.record(doc, self.xml(doc))
            for rates, rows in self.printed(doc):
                self.assertEqual(rates, ['15.0', '15.0'])
                self.assertEqual(
                    rows[-5:],
                    [
                        ('رسوم خدمة 10%', 5.6),
                        ('رسوم توصيل', 10.0),
                        ('Total Taxable Amount', 71.6),
                        ('VAT Amount', 10.74),
                        ('Total With VAT', 82.34),
                    ],
                )

    def test_a_draft_prints_as_it_will(self):
        draft = self.charged(self.FOOD, DELIVERY, inc=0)
        self.assertEqual(document_charges.declared_charges(draft).rows, [], 'its company sends no XML')
        with mock.patch.object(document_charges.ZATCABusinessSettings, 'is_enabled_for_company', return_value=True):
            for _rates, rows in self.printed(draft):
                self.assertEqual(
                    rows[-4:],
                    [
                        ('رسوم توصيل', 10.0),
                        ('Total Taxable Amount', 66.0),
                        ('VAT Amount', 9.9),
                        ('Total With VAT', 75.9),
                    ],
                )
            cart = frappe.copy_doc(draft)  # a till asks before its sale is saved
            cart.calculate_taxes_and_totals()
            self.assertEqual(document_charges.declared_charges(cart).total, 10)

    def test_an_invoice_without_a_charge_and_one_signed_before_print_as_they_did(self):
        plain, taxed = self.draft(self.FOOD, inc=0), self.charged(self.FOOD, DELIVERY, inc=0)
        untaxed = self.charged(self.FOOD, DELIVERY, taxed=False, inc=0)
        for doc, vat, total in ((plain, 8.4, 64.4), (taxed, 19.9, 75.9), (untaxed, 18.4, 74.4)):
            doc.submit()
            self.record(doc, f'<cbc:TaxAmount currencyID="SAR">{vat}</cbc:TaxAmount>')  # what its QR code holds
            for rates, rows in self.printed(doc):
                self.assertEqual(rates, ['15.0', '15.0'])
                self.assertEqual(
                    rows[-3:], [('Total Taxable Amount', 56.0), ('VAT Amount', vat), ('Total With VAT', total)]
                )
