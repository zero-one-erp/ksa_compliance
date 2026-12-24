# Copyright (c) 2024, Lavaloon and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt
from datetime import datetime

from ksa_compliance.invoice import charges_beside_vat_by_invoice


def refuse_unreadable_company(company) -> None:
    """ZerOne: both ZATCA reports read the chosen company in raw SQL, so Frappe applies no user permission to it and
    neither has a Company column for one to work on. The company is checked here, as the sending list does:
    PermissionError without Sales Invoice read, or for a company the user's Company permissions do not allow."""
    from ksa_compliance.zatca_sending import _user_may_read_company

    frappe.has_permission('Sales Invoice', 'read', throw=True)
    if not company or not _user_may_read_company(company, 'Sales Invoice'):
        raise frappe.PermissionError(_('Not permitted for company {0}').format(company))


def execute(filters=None):
    columns, data, chart, report_summary = [], [], None, []
    if not filters:
        return

    df = datetime.strptime(filters['from_date_filter'], '%Y-%m-%d')
    dt = datetime.strptime(filters['to_date_filter'], '%Y-%m-%d')
    if dt < df:
        frappe.throw(
            msg="""To date must be after From date.
                        error_code='InvalidDateRange',
                        code=400
                        """
        )
    refuse_unreadable_company(filters.get('company_filter'))
    try:
        data = get_zatca_integration_details_data(filters=filters)
        columns = get_columns()
        records_count = len(data)
        report_summary = [
            {
                'value': records_count,
                'label': _('Number of records'),
                'datatype': 'Number',
            },
        ]

        values = {}
        labels = []
        colors = []
        for row in data:
            if row['integration_status'] not in labels:
                labels.append(row['integration_status'])
            if row['integration_status'] not in values:
                values[row['integration_status']] = 1
            else:
                values[row['integration_status']] += 1

        for label in labels:
            if label == 'Accepted':
                colors.append('green')
            elif label == 'Rejected':
                colors.append('red')
            elif label == 'Resend':
                colors.append('blue')
            elif label == 'Accepted with warnings':
                colors.append('yellow')
        chart = get_pie_chart_data(
            title=_('ZATCA Integration Status'), labels=labels, values=values, height=250, colors=colors
        )

        # return columns, data, message, chart, report_summary, primitive_summary
        return columns, data, None, chart, report_summary

    except Exception as ex:
        frappe.throw(msg=f"""{str(ex)}""")


def get_zatca_integration_details_data(filters):
    query = """
                SELECT 
                    inv.name AS invoice_id,
                    IFNULL(zi.integration_status,'N/A') integration_status,
                    inv.posting_date,
                    inv.net_total,
                    inv.total_taxes_and_charges,
                    inv.grand_total
                FROM
                    `tabSales Invoice Additional Fields` zi
                RIGHT JOIN `tabSales Invoice` inv
                ON inv.name = zi.sales_invoice
                WHERE inv.company = %(company)s
                AND inv.posting_date BETWEEN %(from_date)s AND %(to_date)s
                AND zi.is_latest = 1
                AND (%(integration_status_filter)s = 'All' OR zi.integration_status = %(integration_status_filter)s)
            """
    # ZerOne: the status condition was «... AND (all) OR (one status)», so a chosen status listed that status's
    # invoices of every company, every date and every generation; and the to date ran a day over (posting_date is a
    # date). One parenthesised condition now, under the company, the dates and the latest record.

    rows = frappe.db.sql(
        query=query,
        values={
            'from_date': filters['from_date_filter'],
            'to_date': filters['to_date_filter'],
            'company': filters['company_filter'],
            'integration_status_filter': filters['integration_status_filter'],
        },
        as_dict=1,
    )
    # ZerOne: the VAT, without a delivery or service charge, as the invoice's QR and its paper state it
    charges = charges_beside_vat_by_invoice(invoices_of(filters))
    for row in rows:
        leave_out_of_vat(row, charges.get(row.invoice_id))
    return rows


def invoices_of(filters) -> dict:
    """The sales invoices of the report's company and days."""
    days = [filters['from_date_filter'], filters['to_date_filter']]
    return {'company': filters['company_filter'], 'posting_date': ['between', days]}


def leave_out_of_vat(row, charges) -> None:
    """Take what is no VAT off a row's «VAT» (`total_taxes_and_charges`), to the 9 decimals the database keeps."""
    if charges:
        row.total_taxes_and_charges = flt(flt(row.total_taxes_and_charges) - charges, 9)


def get_columns():
    return [
        {
            'label': _('Invoice ID'),
            'fieldname': 'invoice_id',
            'fieldtype': 'Link',
            'options': 'Sales Invoice',
            'width': 200,
        },
        {
            'label': _('ZATCA Integration Status'),
            'fieldname': 'integration_status',
            'fieldtype': 'Data',
            'width': 200,
        },
        {
            'label': _('Posting Date'),
            'fieldname': 'posting_date',
            'fieldtype': 'Date',
            'width': 200,
        },
        {
            'label': _('Net Amount'),
            'fieldname': 'net_total',
            'fieldtype': 'Currency',
            'width': 200,
        },
        {
            'label': _('VAT Amount'),
            'fieldname': 'total_taxes_and_charges',
            'fieldtype': 'Currency',
            'width': 200,
        },
        {
            'label': _('Grand Total'),
            'fieldname': 'grand_total',
            'fieldtype': 'Currency',
            'width': 200,
        },
    ]


def get_pie_chart_data(title, labels: [], values: [], height=250, colors=None):
    options = {
        'title': title,
        'data': {'labels': labels, 'datasets': [{'values': [values[label] for label in labels]}]},
        'type': 'pie',
        'height': height,
        'colors': colors,
    }

    return options
