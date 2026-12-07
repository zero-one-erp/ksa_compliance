"""A ksa_compliance table's row is written only through its document (ZR-2187).

Before: a Customer's buyer ID (custom_additional_ids: the CR zerone_business checks, the IDs ZATCA's XML and the print
read) could be added, changed or deleted on its own through Frappe's generic doors (REST on Additional Buyer IDs,
frappe.client.save, bulk delete) with only the Customer's permission, so the Customer's validate and doc events never
saw it. ksa_compliance declares its three tables in the hook zerone_rows_through_parent
(tests/test_zerone_rows_through_parent.py keeps the list whole); zerone_tenant's row guard (child_rows.py,
THROUGH_PARENT_HOOK, zerone_tenant #156) refuses every standalone write of them, for every user.

TestParentPathStillWrites always runs: the Customer's own save and Frappe's frappe.client.insert, set_value and delete
of a row (which go through the parent) write the rows, with or without the guard. TestStandaloneWriteRefused is
skipped, by name, on a site without zerone_tenant or whose zerone_tenant predates the declared tables; each refusal it
asserts carries the guard's own words, so no other PermissionError can stand in for it.
"""

import uuid

import frappe

from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

CUSTOMER = 'Customer'
IDS = 'Additional Buyer IDs'
FIELD = 'custom_additional_ids'
DECLARED = (IDS, 'Additional Seller IDs', 'ZATCA Return Against Reference')
#: zerone_tenant child_rows.refuse()'s words (untranslated: the tests run in English).
REFUSED = 'This row can only be changed through its document.'


def holders(child):
    """(parent DocType, table field) of each document that holds this child DocType: DocField or Custom Field."""
    tables = {'options': child, 'fieldtype': ['in', ['Table', 'Table MultiSelect']]}
    fields = ['parent', 'fieldname']
    found = [(r.parent, r.fieldname) for r in frappe.get_all('DocField', filters=tables, fields=fields)]
    found += [(r.dt, r.fieldname) for r in frappe.get_all('Custom Field', filters=tables, fields=['dt', 'fieldname'])]
    return found


class CustomerWithIds(ZeroneSiteTestCase):
    """A Customer holding two buyer IDs, rolled back after each test."""

    def setUp(self):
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


class TestParentPathStillWrites(CustomerWithIds):
    """With or without the guard: the ways that go through the Customer write its IDs."""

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


class TestStandaloneWriteRefused(CustomerWithIds):
    """On a site whose zerone_tenant reads the hook: every standalone write of a declared table is refused by it."""

    def setUp(self):
        if 'zerone_tenant' not in frappe.get_installed_apps():
            self.skipTest("zerone_tenant's row guard (child_rows.py) is not installed on this site")
        from zerone_tenant import child_rows

        if not hasattr(child_rows, 'THROUGH_PARENT_HOOK'):
            self.skipTest("this site's zerone_tenant predates the declared tables (zerone_tenant #156)")
        super().setUp()

    def refused(self):
        """The guard's own refusal, not any PermissionError."""
        return self.assertRaisesRegex(frappe.PermissionError, REFUSED.replace('.', r'\.'))

    def test_every_declared_table_refuses_a_row_inserted_on_its_own(self):
        declared = frappe.get_hooks('zerone_rows_through_parent')
        for child in DECLARED:
            self.assertIn(child, declared)
            places = holders(child)
            self.assertTrue(places, child)
            for parenttype, parentfield in places:
                with self.subTest(child=child, parent=parenttype), self.refused():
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

        name = self.customer.get(FIELD)[0].name

        def changed():
            # A fresh row for each door: a refused save has already stamped `modified` in memory, which Frappe's
            # check_if_latest would refuse on the next door with a TimestampMismatchError, not the guard's words.
            row = frappe.get_doc(IDS, name)
            row.value = 'changed'
            return row

        with self.refused():
            changed().save(ignore_permissions=True)
        with self.refused():
            save(changed().as_dict())  # the REST door's own code path
        with self.refused():
            frappe.delete_doc(IDS, name, ignore_permissions=True)  # REST DELETE on the child DocType
        self.assertEqual(self.stored(), ['A1', 'B2'])
