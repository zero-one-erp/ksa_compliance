"""A ksa_compliance table's row is written only through its document (ZR-2187), on a site with zerone_tenant's row
guard that reads the hook zerone_rows_through_parent (zerone_tenant #156, THROUGH_PARENT_HOOK).

Before: a Customer's buyer ID (custom_additional_ids: the CR zerone_business checks, the IDs ZATCA's XML and the print
read) could be added, changed or deleted on its own through Frappe's generic doors (REST on Additional Buyer IDs,
frappe.client.save, bulk delete) with only the Customer's permission, so the Customer's validate and doc events never
saw it. ksa_compliance declares its three tables (tests/test_zerone_rows_through_parent.py keeps the list whole); the
guard refuses every standalone write of them, for every user. The Customer's own save and Frappe's
frappe.client.insert, delete and set_value of a row (which go through the parent) still work.

Skipped, by name, on a site without zerone_tenant or whose zerone_tenant predates the declared tables.
"""

import uuid

import frappe

from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

CUSTOMER = 'Customer'
IDS = 'Additional Buyer IDs'
FIELD = 'custom_additional_ids'


def holders(child):
    """(parent DocType, table field) of each document that holds this child DocType: DocField or Custom Field."""
    tables = {'options': child, 'fieldtype': ['in', ['Table', 'Table MultiSelect']]}
    fields = ['parent', 'fieldname']
    found = [(r.parent, r.fieldname) for r in frappe.get_all('DocField', filters=tables, fields=fields)]
    found += [(r.dt, r.fieldname) for r in frappe.get_all('Custom Field', filters=tables, fields=['dt', 'fieldname'])]
    return found


class TestRowsThroughParent(ZeroneSiteTestCase):
    def setUp(self):
        if 'zerone_tenant' not in frappe.get_installed_apps():
            self.skipTest("zerone_tenant's row guard (child_rows.py) is not installed on this site")
        from zerone_tenant import child_rows

        if not hasattr(child_rows, 'THROUGH_PARENT_HOOK'):
            self.skipTest("this site's zerone_tenant predates the declared tables (zerone_tenant #156)")
        super().setUp()
        token = 'zs-rows-' + uuid.uuid4().hex[:8]
        group = (
            frappe.db.get_value('Customer Group', {'is_group': 0}, 'name')
            or frappe.get_doc(
                {
                    'doctype': 'Customer Group',
                    'customer_group_name': token,
                    'parent_customer_group': frappe.db.get_value(
                        'Customer Group', {'is_group': 1}, 'name', order_by='lft asc'
                    ),
                }
            )
            .insert(ignore_permissions=True)
            .name
        )
        self.customer = frappe.get_doc(
            {
                'doctype': CUSTOMER,
                'customer_name': token,
                'customer_type': 'Individual',
                'customer_group': group,
                FIELD: [
                    {'type_name': 'Other ID', 'type_code': 'OTH', 'value': 'A1'},
                    {'type_name': 'Sagia License', 'type_code': 'SAG', 'value': 'B2'},
                ],
            }
        ).insert(ignore_permissions=True)

    def stored(self):
        return [
            r.value
            for r in frappe.get_all(
                IDS,
                filters={'parent': self.customer.name, 'parenttype': CUSTOMER},
                fields=['value'],
                order_by='idx asc',
            )
        ]

    def test_every_declared_table_refuses_a_row_inserted_on_its_own(self):
        declared = frappe.get_hooks('zerone_rows_through_parent')
        for child in (IDS, 'Additional Seller IDs', 'ZATCA Return Against Reference'):
            self.assertIn(child, declared)
            places = holders(child)
            self.assertTrue(places, child)
            for parenttype, parentfield in places:
                with self.subTest(child=child, parent=parenttype), self.assertRaises(frappe.PermissionError):
                    frappe.get_doc(
                        {
                            'doctype': child,
                            'parenttype': parenttype,
                            'parent': self.customer.name,
                            'parentfield': parentfield,
                        }
                    ).insert(ignore_permissions=True)
        self.assertEqual(self.stored(), ['A1', 'B2'])

    def test_a_stored_buyer_id_is_neither_saved_nor_deleted_on_its_own(self):
        from frappe.client import save

        row = frappe.get_doc(IDS, self.customer.get(FIELD)[0].name)
        row.value = 'changed'
        with self.assertRaises(frappe.PermissionError):
            row.save(ignore_permissions=True)
        with self.assertRaises(frappe.PermissionError):
            save(row.as_dict())  # the REST door's own code path
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc(IDS, row.name, ignore_permissions=True)  # REST DELETE on the child DocType
        self.assertEqual(self.stored(), ['A1', 'B2'])

    def test_the_customers_own_save_still_writes_its_ids(self):
        customer = frappe.get_doc(CUSTOMER, self.customer.name)
        customer.get(FIELD)[0].value = 'A9'
        customer.remove(customer.get(FIELD)[1])
        customer.append(FIELD, {'type_name': 'Other ID', 'type_code': 'OTH', 'value': 'C3'})
        customer.save(ignore_permissions=True)
        self.assertEqual(self.stored(), ['A9', 'C3'])

    def test_frappes_row_doors_that_go_through_the_customer_still_work(self):
        from frappe.client import delete, insert, set_value

        insert(
            {
                'doctype': IDS,
                'parenttype': CUSTOMER,
                'parent': self.customer.name,
                'parentfield': FIELD,
                'type_name': 'Other ID',
                'type_code': 'OTH',
                'value': 'C3',
            }
        )
        rows = frappe.get_all(
            IDS, filters={'parent': self.customer.name, 'parenttype': CUSTOMER}, fields=['name'], order_by='idx asc'
        )
        set_value(IDS, rows[0].name, 'value', 'A9')
        delete(IDS, rows[1].name)
        self.assertEqual(self.stored(), ['A9', 'C3'])
