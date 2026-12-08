"""Every table of ksa_compliance changes only through its document (ZR-2187).

Frappe 16.36.1 lets a child row be written on its own (REST v1/v2 POST, PUT and DELETE on the child DocType,
frappe.client.save and bulk_update, savedocs, the list view's bulk delete), asking only the parent's permission. The
buyer's IDs on a Customer (custom_additional_ids: the CR zerone_business checks, the IDs ZATCA's XML and the print's
party box read), the seller's IDs on a Branch and on ZATCA Business Settings, and a return's references on a Sales
Invoice are validated by their document (Branch's one-CRN rule, the business settings' checks, zerone_business's
Customer rules), which a row written alone skipped. zerone_tenant's fleet-wide row guard (child_rows.py) refuses every
standalone write of a child DocType an installed app lists in the hook `zerone_rows_through_parent`. ksa_compliance
lists every table it defines, no more: a new table is refused here until it is declared.

Pure: hooks.py is read with runpy and the DocType and Custom Field JSON files from the package; nothing imports frappe.
The site test is ksa_compliance/test_zerone_rows_through_parent.py.
"""

import json
import runpy
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / 'ksa_compliance'
#: The hook zerone_tenant's child_rows.THROUGH_PARENT_HOOK reads (zerone_tenant #156).
HOOK = 'zerone_rows_through_parent'
TABLE_TYPES = ('Table', 'Table MultiSelect')


def doctypes():
    """Every DocType this app defines: name -> its JSON."""
    found = {}
    for path in sorted(PACKAGE.glob('*/doctype/*/*.json')):
        if path.stem != path.parent.name:
            continue
        data = json.loads(path.read_text('utf-8'))
        if isinstance(data, dict) and data.get('doctype') == 'DocType':
            found[data['name']] = data
    return found


def table_fields():
    """(parent DocType, fieldname, child DocType) of every table field this app defines: on its own DocTypes and as
    Custom Fields on other apps' DocTypes (custom/*.json)."""
    fields = []
    for name, data in doctypes().items():
        fields += [
            (name, f['fieldname'], f.get('options'))
            for f in data.get('fields', [])
            if f.get('fieldtype') in TABLE_TYPES
        ]
    for path in sorted(PACKAGE.glob('*/custom/*.json')):
        data = json.loads(path.read_text('utf-8'))
        fields += [
            (f['dt'], f['fieldname'], f.get('options'))
            for f in data.get('custom_fields', [])
            if f.get('fieldtype') in TABLE_TYPES
        ]
    return fields


class TestRowsThroughParent(unittest.TestCase):
    def setUp(self):
        self.hooks = runpy.run_path(str(PACKAGE / 'hooks.py'))
        self.doctypes = doctypes()

    def test_every_table_ksa_compliance_defines_is_declared(self):
        tables = sorted(name for name, data in self.doctypes.items() if data.get('istable'))
        self.assertEqual(tables, ['Additional Buyer IDs', 'Additional Seller IDs', 'ZATCA Return Against Reference'])
        self.assertEqual(sorted(self.hooks.get(HOOK, [])), tables)

    def test_every_declared_name_is_this_apps_own_table(self):
        # zerone_tenant ignores a name an app does not own (a child DocType of another app's module): each declared
        # name is a table DocType this package defines, in one of its modules (modules.txt).
        modules = {line.strip() for line in (PACKAGE / 'modules.txt').read_text('utf-8').splitlines() if line.strip()}
        for name in self.hooks.get(HOOK, []):
            with self.subTest(name=name):
                self.assertIn(name, self.doctypes)
                self.assertTrue(self.doctypes[name].get('istable'))
                self.assertIn(self.doctypes[name].get('module'), modules)

    def test_the_declaration_is_a_plain_list_of_names_each_once(self):
        declared = self.hooks.get(HOOK)
        self.assertIsInstance(declared, list)
        self.assertTrue(all(isinstance(name, str) for name in declared))
        self.assertEqual(len(declared), len(set(declared)))

    def test_every_table_field_ksa_compliance_adds_holds_a_declared_table(self):
        # The Customer's buyer IDs, the Branch's and the business settings' seller IDs, the invoice's return
        # references and the additional fields' buyer IDs: each is written only through its document.
        declared = set(self.hooks.get(HOOK, []))
        fields = table_fields()
        self.assertIn(('Customer', 'custom_additional_ids', 'Additional Buyer IDs'), fields)
        for parent, fieldname, child in fields:
            if child in self.doctypes:
                self.assertIn(child, declared, f'{parent}.{fieldname}')


if __name__ == '__main__':
    unittest.main()
