import frappe

SIAF = 'Sales Invoice Additional Fields'


def execute():
    """The ZATCA record's `creation` carries an index (owner D-20261124-1010 «z3 A», review of PR 30).

    The not-cleared alert (zatca_sending.alert_uncleared_standard) reads the records of the last 7 days by their
    creation every 10 minutes. Frappe v16 indexes `creation` on every table (frappe.patches.v16_0
    .switch_default_sort_order), but that is Frappe's choice and not this app's, so the app makes sure of it here.
    A site that has an index starting with `creation` already, under any name, is left as it is; one that has none
    gets Frappe's own name for it, `creation`. The patch can run again."""
    table = f'tab{SIAF}'
    by_column = getattr(frappe.db, 'get_column_index', None)  # MariaDB's; elsewhere the name is checked
    if (by_column and by_column(table, 'creation', unique=False)) or frappe.db.has_index(table, 'creation'):
        return
    frappe.db.add_index(SIAF, ['creation'], index_name='creation')
