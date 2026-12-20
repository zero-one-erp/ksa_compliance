import frappe

from ksa_compliance import zatca_cleared_copy as cleared_copy


def execute():
    """ZR-960: standard (B2B) invoices ZATCA cleared before its cleared copy was kept. The copy is taken from the
    record's own integration logs (ZATCA's answers, newest first) when one of them has it for this UUID; otherwise the
    record is marked missing, for follow-up. Only records with a blank cleared_copy are written, so a kept copy is
    never replaced and the patch can run again."""
    from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields import (
        logged_answers,
    )

    rows = frappe.db.sql(
        """select name, uuid from `tabSales Invoice Additional Fields`
            where docstatus = 1 and invoice_type_transaction like '01%%'
            and integration_status in %(statuses)s and ifnull(cleared_copy, '') = ''""",
        {'statuses': cleared_copy.CLEARED_STATUSES},
        as_dict=True,
    )
    for row in rows:
        xml, _reason = cleared_copy.first_copy(logged_answers(row.name), row.uuid)
        if xml is None:
            values = {'cleared_copy': cleared_copy.MISSING}
        else:
            values = {
                'cleared_copy': cleared_copy.KEPT,
                'cleared_xml': xml,
                'cleared_xml_sha256': cleared_copy.fingerprint(xml),
            }
        frappe.db.set_value('Sales Invoice Additional Fields', row.name, values, update_modified=False)
