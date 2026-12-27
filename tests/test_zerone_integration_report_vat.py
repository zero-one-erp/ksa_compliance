"""No bench needed: the «VAT» of the two ZATCA integration reports leaves out a delivery or service charge.

Both reports printed `total_taxes_and_charges`, ERPNext's one total of the VAT and every other addition to a bill, under
«VAT Amount» and «VAT Total Amount»: 21.25 for a sale with 11.25 of VAT and a delivery charge of 10.00, whose QR and
paper say 11.25. The real reports, `invoice.py` and `tax_rows.py` run here over tables in memory. The same reports on a
real site, its own query included: ksa_compliance/test_zerone_zatca_sending.py, TestIntegrationDetailsReport.
"""

import importlib
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tax_rows_cases import ACCOUNTS, CASES, DELIVERY, TAX_5, VAT, row
from test_zerone_charges_beside_vat import PACKAGE, ChargesCase, Dict, invoice

REPORTS = 'ksa_compliance.ksa_compliance.report'
FILTERS = {
    'from_date_filter': '2026-12-01',
    'to_date_filter': '2026-12-31',
    'company_filter': 'C',
    'integration_status_filter': 'All',
}


class ReportCase(ChargesCase):
    """The site's tables: `sales` (what each invoice holds) and `status` (what ZATCA answered on it)."""

    def setUp(self):
        super().setUp()
        self.sales, self.status, self.asked = {}, {}, []
        frappe = sys.modules['frappe']
        frappe.get_all = self.get_all
        frappe.db.sql = self.sql
        sys.modules['ksa_compliance.ksa_compliance'].__path__ = [str(PACKAGE / 'ksa_compliance')]
        for name in [name for name in sys.modules if name.startswith(REPORTS)]:
            sys.modules.pop(name)
        self.details = importlib.import_module(f'{REPORTS}.zatca_integration_details.zatca_integration_details')
        self.summary = importlib.import_module(f'{REPORTS}.zatca_integration_summary.zatca_integration_summary')

    def add(self, name, status, *taxes, **over):
        sale = invoice(*taxes, **{'name': name, 'docstatus': 1, **over})
        # The company's own currency at a rate of 2, so that one read for the other shows
        for idx, tax in enumerate(sale.taxes, 1):
            tax.update(parent=name, idx=idx)
            for field in ('tax_amount', 'tax_amount_after_discount_amount'):
                tax[f'base_{field}'] = None if tax[field] is None else tax[field] * 2
        self.sales[name], self.status[name] = sale, status
        return sale

    def get_all(self, doctype, filters=None, or_filters=None, fields=None, pluck=None, **more):
        self.asked.append((doctype, filters))
        if doctype == 'Account':
            return [name for name, (kind, _root) in ACCOUNTS.items() if kind == filters['account_type']]
        if doctype == 'Sales Invoice':
            self.assertTrue(more.get('distinct'), 'an invoice with two such rows is one invoice')
            (_t, _idx, _more_than, first), (_u, _head, _not_in, typed) = or_filters
            return [
                sale.name
                for sale in self.sales.values()
                if sale.docstatus == filters.get('docstatus', sale.docstatus)
                and any(tax.idx > first or tax.account_head not in typed for tax in sale.taxes)
            ]
        if doctype == 'Sales Taxes and Charges':
            rows = [tax for name in filters['parent'][1] for tax in self.sales[name].taxes]
            return [
                Dict({field.split(' as ')[-1]: tax.get(field.split(' as ')[0]) for field in fields}) for tax in rows
            ]
        if doctype == 'Sales Invoice Additional Fields':
            return [Dict(sales_invoice=n, integration_status=self.status[n]) for n in filters['sales_invoice'][1]]
        raise AssertionError(doctype)

    def sql(self, query, values, as_dict):
        sales = [sale for sale in self.sales.values()]
        rows = [
            Dict(
                invoice_id=sale.name,
                integration_status=self.status[sale.name] or 'N/A',
                net_total=75.0,
                total_taxes_and_charges=sale.total_taxes_and_charges,
                grand_total=sale.grand_total,
            )
            for sale in sales
        ]
        if 'GROUP BY' not in query:
            return rows
        found = {}
        for line in rows:
            total = found.setdefault(
                line.integration_status,
                Dict(integration_status=line.integration_status, records_count=0, total_taxes_and_charges=0.0),
            )
            total.records_count += 1
            total.total_taxes_and_charges += line.total_taxes_and_charges
        return list(found.values())

    def vat_of_each(self):
        rows = self.details.get_zatca_integration_details_data(dict(FILTERS))
        return {line.invoice_id: line.total_taxes_and_charges for line in rows}

    def vat_by_status(self):
        rows = self.summary.get_zatca_integration_summary_data(dict(FILTERS))
        return {line.integration_status: round(line.total_taxes_and_charges, 9) for line in rows}


class TestTheReports(ReportCase):
    def test_the_vat_of_each_invoice_leaves_a_charge_out(self):
        self.add('PLAIN', 'Accepted', VAT)
        self.add('DELIVERED', 'Accepted', VAT, DELIVERY)
        self.assertEqual(self.vat_of_each(), {'PLAIN': 11.25, 'DELIVERED': 11.25})

    def test_every_sale_of_the_rule_s_own_table(self):
        for number, (_name, taxes, _beside) in enumerate(CASES):
            self.add(f'S-{number}', 'Accepted', *taxes)
        shown = self.vat_of_each()
        for number, (name, _taxes, beside) in enumerate(CASES):
            with self.subTest(name):
                sale = self.sales[f'S-{number}']
                self.assertAlmostEqual(shown[sale.name], sale.total_taxes_and_charges - beside, places=9)

    def test_a_status_adds_up_the_vat_of_its_own_invoices(self):
        self.add('PLAIN', 'Accepted', VAT)
        self.add('DELIVERED', 'Accepted', VAT, DELIVERY)
        self.add('REFUSED', 'Rejected', VAT, DELIVERY)
        self.add('UNSENT', None, VAT, DELIVERY)
        self.assertEqual(self.vat_by_status(), {'Accepted': 22.5, 'Rejected': 11.25, 'N/A': 11.25})

    def test_a_credit_note_takes_its_own_vat_back(self):
        back = [row('KSA VAT 15%', 'VAT 15% - C', -11.25, 15), row('رسوم توصيل', 'Delivery - C', -10.0)]
        self.add('BACK', 'Accepted', *back, net=-75.0)
        self.assertEqual(self.vat_of_each(), {'BACK': -11.25})

    def test_a_company_without_a_charge_reads_no_tax_row_and_keeps_its_figures(self):
        self.add('PLAIN', 'Accepted', VAT)
        self.assertEqual((self.vat_of_each(), self.vat_by_status()), ({'PLAIN': 11.25}, {'Accepted': 11.25}))
        self.assertEqual({doctype for doctype, _filters in self.asked}, {'Account', 'Sales Invoice'})

    def test_both_ask_for_the_company_and_the_days_they_were_given(self):
        self.vat_of_each()
        self.vat_by_status()
        window = {'company': 'C', 'posting_date': ['between', ['2026-12-01', '2026-12-31']]}
        asked = [filters for doctype, filters in self.asked if doctype == 'Sales Invoice']
        self.assertEqual(asked, [window, {**window, 'docstatus': 1}])


class TestTheFunction(ReportCase):
    def test_only_the_invoices_that_hold_a_charge_are_in_it(self):
        self.add('PLAIN', 'Accepted', VAT)
        self.add('DELIVERED', 'Accepted', VAT, DELIVERY)
        self.assertEqual(self.rule.charges_beside_vat_by_invoice({}), {'DELIVERED': 10.0})

    def test_sales_of_the_same_rows_are_told_apart_once_and_each_keeps_its_own_amounts(self):
        """A busy month is thousands of sales with the rows of one template."""
        for name, amount in (('A', 10.0), ('B', 7.5), ('C', 12.25)):
            self.add(
                name, 'Accepted', VAT, {**DELIVERY, 'tax_amount': amount, 'tax_amount_after_discount_amount': amount}
            )
        with mock.patch.object(self.rule.tax_rows, 'split', wraps=self.rule.tax_rows.split) as split:
            self.assertEqual(self.rule.charges_beside_vat_by_invoice({}), {'A': 10.0, 'B': 7.5, 'C': 12.25})
        self.assertEqual(split.call_count, 1)

    def test_two_sales_that_differ_in_one_thing_the_rule_reads_are_two_kinds(self):
        """A row at 0% with an amount is its items' own rates, surer than the «ضريبة 5%» beside it. Change any one thing
        the rule reads of it and it is not: the two sales must not answer for each other."""
        items_rates = row('By item', 'Duties - C', 11.25, 0)
        for changed in (
            {'description': 'رسوم توصيل'},
            {'account_head': 'Other costs - C'},
            {'rate': 5},
            {'charge_type': 'Actual'},
            {'tax_amount': 0.0, 'tax_amount_after_discount_amount': 0.0},
        ):
            with self.subTest(changed):
                self.sales.clear()
                self.add('ONE', 'Accepted', items_rates, TAX_5)
                self.add('OTHER', 'Accepted', {**items_rates, **changed}, TAX_5)
                each = {name: self.rule.charges_beside_vat(sale) for name, sale in self.sales.items()}
                self.assertNotEqual(each['ONE'], each['OTHER'], 'the two must differ for this to show anything')
                told = self.rule.charges_beside_vat_by_invoice({})
                self.assertEqual({'ONE': 0.0, 'OTHER': 0.0, **told}, each)

    def test_the_company_s_own_currency_when_asked(self):
        self.add('ABROAD', 'Accepted', VAT, DELIVERY)
        self.assertEqual(self.rule.charges_beside_vat_by_invoice({}, base=True), {'ABROAD': 20.0})


if __name__ == '__main__':
    unittest.main()
