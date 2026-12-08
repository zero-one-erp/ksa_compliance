"""ZR-2537: a credit or debit note states its reason whichever way it is submitted (BR-KSA-17).
ZR-2536: the XML's payable total is what the invoice charges, on a discounted bill and on a refund too.

Real ERPNext documents on an invented Saudi company, rolled back. Nothing is signed or sent.
"""

import re
import uuid
from unittest import mock

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

from ksa_compliance import return_reason, test_zerone_xml_totals
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

OUT_OF_SCOPE = 'Services outside scope of tax / Not subject to VAT || {manual entry}'
REASON = 'العميل أعاد الصنف'
FIRST_HASH = 'NWZlY2ViNjZmZmM4NmYzOGQ5NTI3ODZjNmQ2OTZjNzljMmRiYzIzOWRkNGU5MWI0NjcyOWQ3M2EyN2ZiNTdlOQ=='


class BillCase(ZeroneSiteTestCase):
    def new(self, **values):
        return frappe.get_doc(values).insert(ignore_permissions=True)

    def root(self, doctype):
        return frappe.db.get_value(doctype, {'is_group': 1}, 'name', order_by='lft asc')

    def setUp(self):
        super().setUp()
        token = 'ZRR' + uuid.uuid4().hex[:8]
        self.company = test_zerone_xml_totals.TestRestaurantBillXml.saudi_company(token)
        self.category = {
            inc: self.new(doctype='Tax Category', title=f'{token}{inc}', custom_zatca_category='Standard rate').name
            for inc in (1, 0)
        }
        parent = frappe.db.get_value(
            'Account', {'company': self.company, 'root_type': 'Liability', 'is_group': 1}, 'name', order_by='lft desc'
        )
        account = self.new(doctype='Account', account_name=token, company=self.company, parent_account=parent,
                           account_type='Tax', account_currency='SAR').name
        self.tax = {
            inc: self.new(doctype='Sales Taxes and Charges Template', title=f'{token}{inc}', company=self.company,
                          tax_category=self.category[inc],
                          taxes=[{'charge_type': 'On Net Total', 'account_head': account, 'description': 'VAT 15%',
                                  'rate': 15, 'included_in_print_rate': inc}]).name
            for inc in (1, 0)
        }
        out = self.new(doctype='Item Tax Template', title=token, company=self.company,
                       custom_zatca_item_tax_category=OUT_OF_SCOPE, custom_category_reason='تأمين صحون مسترد',
                       taxes=[{'tax_type': account, 'tax_rate': 0, 'not_applicable': 1}]).name
        self.price_list = self.new(doctype='Price List', price_list_name=token, enabled=1, selling=1, currency='SAR').name
        group = self.new(doctype='Customer Group', customer_group_name=token,
                         parent_customer_group=self.root('Customer Group')).name
        territory = self.new(doctype='Territory', territory_name=token, parent_territory=self.root('Territory')).name
        self.customer = self.new(doctype='Customer', customer_name=token + ' guest', customer_type='Individual',
                                 customer_group=group, territory=territory).name
        address = self.new(doctype='Address', address_title=self.company, address_line1='Test St', city='Riyadh',
                           country='Saudi Arabia', pincode='12345',
                           links=[{'link_doctype': 'Company', 'link_name': self.company}]).name
        # In memory only: what the XML says of the seller.
        self.settings = frappe.new_doc('ZATCA Business Settings')
        self.settings.update({
            'company': self.company, 'company_address': address, 'currency': 'SAR', 'seller_name': 'Invented Restaurant',
            'vat_registration_number': '300000000000003', 'street': 'Test St', 'building_number': '1234',
            'city': 'Riyadh', 'district': 'Olaya', 'postal_code': '12345', 'country': 'Saudi Arabia',
            'country_code': 'SA', 'company_unit': 'Main', 'company_unit_serial': '1-ZerOne|2-Test|3-1',
            'company_category': 'Restaurant', 'status': 'Active', 'fatoora_server': 'Sandbox', 'tax_rate': 15,
            'zatca_tax_category': 'Standard rate', 'cli_setup': 'Manual',
        })
        self.settings.append('other_ids', {'type_name': 'Commercial Registration Number', 'type_code': 'CRN',
                                           'value': '1010010000'})
        self.settings.name, self.settings.enable_zatca_integration = token, 0
        item_group = self.new(doctype='Item Group', item_group_name=token, parent_item_group=self.root('Item Group')).name
        uom = self.new(doctype='UOM', uom_name=token).name
        self.items = {}
        for key in ('food', 'drink', 'sweet', 'deposit'):
            taxes = [{'item_tax_template': out, 'tax_category': name} for name in self.category.values()]
            self.items[key] = self.new(doctype='Item', item_code=token + key, item_name=key, item_group=item_group,
                                       stock_uom=uom, is_stock_item=0, taxes=taxes if key == 'deposit' else []).name

    def draft(self, rows, inc=1, discount=0, doctype='Sales Invoice', whole_riyals=False):
        doc = frappe.get_doc({
            'doctype': doctype, 'company': self.company, 'taxes_and_charges': self.tax[inc],
            'tax_category': self.category[inc], 'customer': self.customer, 'currency': 'SAR', 'conversion_rate': 1,
            'selling_price_list': self.price_list, 'price_list_currency': 'SAR', 'plc_conversion_rate': 1,
            'ignore_pricing_rule': 1, 'disable_rounded_total': 0 if whole_riyals else 1,
            'apply_discount_on': 'Grand Total', 'discount_amount': discount,
            'items': [{'item_code': self.items[key], 'qty': qty, 'price_list_rate': rate, 'rate': rate}
                      for key, qty, rate in rows],
        })
        doc.set_missing_values()
        doc.set_taxes()
        return doc.insert(ignore_permissions=True)

    def sell(self, rows, **values):
        doc = self.draft(rows, **values)
        doc.submit()
        return doc

    def give_back(self, sale, reason=None):
        note = make_sales_return(sale.name)
        note.custom_return_reason = reason
        return note.insert(ignore_permissions=True)

    def xml(self, doc):
        from ksa_compliance.generate_xml import generate_xml_file
        from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields import (
            sales_invoice_additional_fields as module,
        )
        from ksa_compliance.output_models.e_invoice_output_model import Einvoice

        siaf = frappe.new_doc('Sales Invoice Additional Fields')
        siaf.sales_invoice, siaf.invoice_doctype = doc.name, doc.doctype
        siaf.uuid, siaf.tax_currency, siaf.invoice_counter = str(uuid.uuid4()), 'SAR', 1
        siaf.previous_invoice_hash = FIRST_HASH
        siaf._set_buyer_details(siaf._get_buyer_doc(doc), 'Simplified', doc)
        siaf.sum_of_charges = siaf._compute_sum_of_charges(doc.taxes)
        siaf.invoice_type_transaction = module._get_invoice_type_transaction('Simplified', False)
        siaf.invoice_type_code = siaf._get_invoice_type_code(doc)
        siaf.payment_means_type_code = siaf._get_payment_means_type_code(doc)
        with mock.patch.object(module.ZATCABusinessSettings, 'for_invoice', return_value=self.settings):
            return generate_xml_file(Einvoice(sales_invoice_additional_fields_doc=siaf, invoice_type='Simplified').result)

    def zatca_on(self, on=True):
        """The company sends to ZATCA, for the reason check only: no settings row, so nothing is signed or queued."""
        return mock.patch.object(return_reason, 'ZATCABusinessSettings',
                                 mock.Mock(is_enabled_for_company=mock.Mock(return_value=on)))


class TestReturnReason(BillCase):
    def test_a_credit_note_without_a_reason_stays_a_draft_until_it_has_one(self):
        note = self.give_back(self.sell([('food', 1, 32)]))
        with self.zatca_on():
            for blank in (None, '', '   '):
                note.custom_return_reason = blank
                with self.assertRaises(return_reason.ReturnReasonMissing):
                    note.submit()
                note.reload()
                self.assertEqual(note.docstatus, 0)
            self.assertFalse(frappe.db.exists('GL Entry', {'voucher_no': note.name}))
            note.custom_return_reason = REASON
            note.submit()
        self.assertEqual(note.docstatus, 1)
        self.assertIn(f'<cbc:InstructionNote>{REASON}</cbc:InstructionNote>', self.xml(note))

    def test_a_sale_and_a_company_that_sends_nothing_are_not_asked(self):
        with self.zatca_on():
            sale = self.sell([('food', 1, 32)])
        note = self.give_back(sale)
        with self.zatca_on(False):
            note.submit()
        self.assertEqual(note.docstatus, 1)

    def test_what_is_not_sent_or_already_signed_is_not_asked(self):
        note = frappe._dict(doctype='Sales Invoice', name='ZRR-NONE', company=self.company, is_return=1)
        with self.zatca_on():
            return_reason.require_on_invoice(frappe._dict(note, is_consolidated=1))
            with mock.patch.object(return_reason.frappe.db, 'exists', return_value='PRE-1'):
                return_reason.require_on_invoice(note)
            for asked in (note, frappe._dict(note, is_return=0, is_debit_note=1), frappe._dict(note, doctype='POS Invoice')):
                with self.assertRaises(return_reason.ReturnReasonMissing):
                    return_reason.require_on_invoice(asked)

    def test_a_delivery_return_s_own_credit_note_takes_its_reason(self):
        from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as return_goods

        sent = self.draft([('food', 1, 32)], doctype='Delivery Note')
        sent.submit()
        back = return_goods(sent.name)
        back.issue_credit_note = 1
        back.insert(ignore_permissions=True)
        with self.zatca_on():
            with self.assertRaises(return_reason.ReturnReasonMissing):
                back.submit()
            back.reload()
            back.custom_return_reason = REASON
            back.submit()
        note = frappe.db.get_value('Sales Invoice Item', {'delivery_note': back.name}, 'parent')
        self.assertEqual(frappe.db.get_value('Sales Invoice', note, ['docstatus', 'is_return', 'custom_return_reason']),
                         (1, 1, REASON))

    def test_a_pos_invoice_has_the_field_and_no_fixed_text(self):
        # The till writes its reason wherever the document has the field (zerone_theme pos._partial_return).
        self.assertTrue(frappe.get_meta('POS Invoice').has_field('custom_return_reason'))
        note = self.give_back(self.sell([('food', 1, 32)]), REASON)
        note.doctype = 'POS Invoice'
        real = frappe.get_doc
        with mock.patch.object(frappe, 'get_doc', side_effect=lambda *a, **k: note if a[:1] == ('POS Invoice',) else real(*a, **k)):
            xml = self.xml(note)
        self.assertIn(f'<cbc:InstructionNote>{REASON}</cbc:InstructionNote>', xml)
        self.assertNotIn('Return of goods', xml)

    def test_a_rejected_note_takes_its_missing_reason_once(self):
        note = self.give_back(self.sell([('food', 1, 32)]))
        note.submit()

        def ledger():
            return frappe.get_all('GL Entry', {'voucher_no': note.name}, ['name', 'account', 'debit', 'credit'],
                                  order_by='name')

        before = ledger()
        self.assertTrue(before)
        with self.assertRaises(return_reason.ReturnReasonMissing):
            return_reason.supply('Sales Invoice', note.name, ' ')
        return_reason.supply('Sales Invoice', note.name, REASON)
        return_reason.supply('Sales Invoice', note.name, 'Another')
        self.assertEqual(frappe.db.get_value('Sales Invoice', note.name, 'custom_return_reason'), REASON)
        self.assertEqual(frappe.db.count('Comment', {'reference_name': note.name, 'comment_type': 'Info',
                                                     'content': ['like', f'%{REASON}%']}), 1)
        self.assertEqual(ledger(), before)

    def test_the_list_names_the_notes_zatca_has_not_taken(self):
        note = self.give_back(self.sell([('food', 1, 32)]))
        note.submit()
        record = frappe.get_doc({'doctype': 'Sales Invoice Additional Fields', 'name': 'ZRR-' + note.name,
                                 'invoice_doctype': 'Sales Invoice', 'sales_invoice': note.name, 'is_latest': 1,
                                 'integration_status': 'Rejected', 'docstatus': 1})
        record.db_insert()

        def listed():
            return [(row['name'], row['status']) for row in return_reason.notes_without_reason()
                    if row['company'] == self.company]

        self.assertEqual(listed(), [(note.name, 'Rejected')])
        frappe.db.set_value('Sales Invoice Additional Fields', record.name, 'integration_status', 'Accepted')
        self.assertEqual(listed(), [])


class TestPayableIsTheBill(BillCase):
    FOOD = [('food', 1, 32), ('drink', 2, 12)]
    DISH = [('deposit', 1, 50)]
    #: name, rows, VAT inside the prices, discount, rounded to whole riyals
    BILLS = (
        ('inc-mixeddisc', FOOD + DISH, 1, 10, False),
        ('inc-fooddisc', FOOD, 1, 10, False),
        ('top-fooddisc', FOOD, 0, 10, False),
        ('top-mixeddisc', FOOD + DISH, 0, 10, False),
        ('top-food', FOOD, 0, 0, False),
        ('top-food-riyals', FOOD, 0, 0, True),
        ('top-fooddisc-riyals', FOOD, 0, 10, True),
        ('inc-odd', [('food', 3, 7.35), ('drink', 1, 13.45), ('sweet', 1, 9.99)], 1, 3.33, False),
    )

    def check(self, name, doc):
        head = self.xml(doc).split('<cac:InvoiceLine>')[0]
        totals = head.split('<cac:LegalMonetaryTotal>')[1]

        def amount(tag):
            found = re.search(rf'<cbc:{tag} [^>]*>([^<]+)<', totals)
            return float(found.group(1)) if found else 0.0

        allowances = re.findall(r'<cac:AllowanceCharge>.*?<cbc:Amount [^>]*>([^<]+)<', head, re.S)
        taxable = re.findall(r'<cbc:TaxableAmount [^>]*>([^<]+)<', head)
        exclusive, inclusive, payable = (amount(tag) for tag in ('TaxExclusiveAmount', 'TaxInclusiveAmount', 'PayableAmount'))
        with self.subTest(bill=name):
            self.assertEqual(payable, round(abs(doc.rounded_total or doc.grand_total), 2), 'what the bill charges')
            self.assertEqual(payable, round(inclusive + amount('PayableRoundingAmount'), 2), 'BR-CO-16')
            self.assertEqual(inclusive, round(exclusive + abs(doc.total_taxes_and_charges), 2), 'BR-CO-15')
            self.assertEqual(amount('AllowanceTotalAmount'), round(sum(map(float, allowances)), 2), 'BR-CO-11')
            self.assertEqual(exclusive, round(sum(map(float, taxable)), 2), 'BR-CO-13, BR-S-08')
            self.assertEqual(exclusive, round(abs(doc.net_total), 2), 'the books')

    def test_the_payable_total_is_what_the_bill_charges(self):
        for name, rows, inc, discount, whole in self.BILLS:
            sale = self.sell(rows, inc=inc, discount=discount, whole_riyals=whole)
            self.check(name, sale)
            self.check(name + '-refund', self.give_back(sale, REASON))


class TestDiscountAfterVat(BillCase):
    """«Is Cash or Non Trade Discount»: the bill charges 105 and its XML would say 115."""

    def record(self, after_vat):
        """The invoice's e-invoice record as far as the signing, and whether it got there."""
        from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields import (
            sales_invoice_additional_fields as module,
        )

        invoice = self.draft([('food', 1, 100)], inc=0, discount=10)
        invoice.is_cash_or_non_trade_discount = after_vat
        invoice.save()
        self.assertEqual((invoice.grand_total, invoice.total_taxes_and_charges), (105, 15 if after_vat else 13.7))
        record = module.SalesInvoiceAdditionalFields.create_for_invoice(invoice.name, 'Sales Invoice')
        with (
            mock.patch.object(module.ZATCABusinessSettings, 'for_invoice', return_value=self.settings),
            mock.patch.object(module.SalesInvoiceAdditionalFields, '_prepare_for_zatca') as sign,
        ):
            try:
                record.before_insert()
            except frappe.ValidationError as refusal:
                self.assertIn('Is Cash or Non Trade Discount', str(refusal))
        return sign.called

    def test_no_e_invoice_is_made_for_a_discount_after_vat(self):
        self.assertFalse(self.record(after_vat=1))

    def test_an_ordinary_discount_is_made_as_before(self):
        self.assertTrue(self.record(after_vat=0))
