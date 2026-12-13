import frappe

from ksa_compliance import logger

SIAF = 'Sales Invoice Additional Fields'
INVOICE_DOCTYPES = ('Sales Invoice', 'POS Invoice', 'Payment Entry')


def execute():
    """Additional fields made before the signing unit was stored on them (K1, R-07 c) get their company's unit.

    Only the new `business_settings` column is written, and only where it is empty, so the patch can run again: the
    signed XML, its hash, counter (ICV) and previous hash (PIH), the status and the modified time stay as they are.
    A company's rows get its one Active unit, and only rows made since that unit was created: those it signed. Rows
    made before (by a unit since revoked) and every row of a company with no Active unit, or more than one, stay
    empty; for them each step keeps choosing the unit by company, as before."""
    units = frappe.get_all(
        'ZATCA Business Settings', filters={'status': 'Active'}, fields=['name', 'company', 'creation']
    )
    by_company = {}
    for unit in units:
        by_company.setdefault(unit.company, []).append(unit)

    for company, active in sorted(by_company.items()):
        if len(active) != 1:
            logger.warning(f'Signing unit not stored for {company}: {len(active)} active ZATCA units')
            continue
        unit = active[0]
        for doctype in INVOICE_DOCTYPES:
            # The table name comes from the fixed list above; every value is a parameter
            frappe.db.sql(
                f"""update `tab{SIAF}` siaf join `tab{doctype}` inv on inv.name = siaf.sales_invoice
                    set siaf.business_settings = %(unit)s
                    where siaf.invoice_doctype = %(doctype)s and inv.company = %(company)s
                      and siaf.creation >= %(since)s and ifnull(siaf.business_settings, '') = ''""",
                {'unit': unit.name, 'doctype': doctype, 'company': company, 'since': unit.creation},
            )
