import frappe

from ksa_compliance import logger

UNIT = 'ZATCA Business Settings'


def execute():
    """Each company's one Active ZATCA unit becomes its default unit (K2, R-07 c; Dot, 13 Dec 2026, «a»).

    Only the new `is_default_unit` column is written; a company that already has a marked unit is left as it is, so
    the patch can run again. A company with more than one Active unit gets no mark (none is guessed from age): its
    invoices that no till chose are refused until the platform owner makes one of them the default, and the patch log
    names it."""
    units = frappe.get_all(UNIT, filters={'status': 'Active'}, fields=['name', 'company'])
    by_company = {}
    for unit in units:
        by_company.setdefault(unit.company, []).append(unit.name)

    for company, active in sorted(by_company.items()):
        if frappe.db.exists(UNIT, {'company': company, 'is_default_unit': 1}):
            continue
        if len(active) != 1:
            logger.warning(f'Default ZATCA unit not marked for {company}: {len(active)} active units')
            continue
        frappe.db.set_value(UNIT, active[0], 'is_default_unit', 1, update_modified=False)
