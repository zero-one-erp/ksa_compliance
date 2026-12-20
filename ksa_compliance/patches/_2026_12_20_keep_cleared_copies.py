import frappe

from ksa_compliance import zatca_cleared_copy as cleared_copy

SIAF = 'Sales Invoice Additional Fields'
# Rows written per transaction: each kept copy is tens of kilobytes, so one transaction for a whole site would hold
# row locks and undo for the full run, and a failure would undo it all and stop the migrate
BATCH = 200


def execute():
    """ZR-960: standard (B2B) invoices ZATCA cleared before its cleared copy was kept. The copy is taken from the
    record's own integration logs (ZATCA's answers, newest first) when one of them has it for this UUID and the invoice
    number of the XML that was sent; otherwise the record is marked missing, for follow-up. Only records with a blank
    cleared_copy are written, so a kept copy is never replaced and a run stopped halfway goes on where it stopped.
    Committed every BATCH rows."""
    from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields import (
        logged_answers,
    )

    names = frappe.db.sql_list(
        """select name from `tabSales Invoice Additional Fields`
            where docstatus = 1 and invoice_type_transaction like '01%%'
            and integration_status in %(statuses)s and ifnull(cleared_copy, '') = ''
            order by name""",
        {'statuses': cleared_copy.CLEARED_STATUSES},
    )
    for count, name in enumerate(names, start=1):
        row = frappe.db.get_value(SIAF, name, ['uuid', 'invoice_xml'], as_dict=True)
        signed_xml = row.invoice_xml or frappe.get_doc(SIAF, name).get_signed_xml()
        expected_id = cleared_copy.invoice_id(signed_xml)
        xml, _reason = cleared_copy.first_copy(logged_answers(name), row.uuid, expected_id)
        if xml is None:
            values = {'cleared_copy': cleared_copy.MISSING}
        else:
            values = {
                'cleared_copy': cleared_copy.KEPT,
                'cleared_xml': xml,
                'cleared_xml_sha256': cleared_copy.fingerprint(xml),
            }
        frappe.db.set_value(SIAF, name, values, update_modified=False)
        if count % BATCH == 0:
            frappe.db.commit()
    frappe.db.commit()
