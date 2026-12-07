"""ZerOne: the company's cash customer always gets a simplified (B2C) invoice (ZR-868, owner issue 1, point 6).

zerone_business marks it on the Company (`zerone_cash_customer`); `_get_invoice_type` reads the mark before the
company's invoice mode, so a company on «Standard» still reports a walk-in sale as simplified. The Frappe runner
supplies the connection; the Company's field is set inside a rolled-back savepoint.

The required CI site holds erpnext, payments and ksa_compliance only (no zerone_business, so no Company field and
no Company record). There the tests stand in for the two site reads the code makes (the Company's meta and its
mark) and still run the shipped functions; a site with zerone_business and a Company sets the real field instead.
Neither way skips: a module whose tests all skip proves nothing, and the local CI refuses it.
"""

from unittest import mock

import frappe

from ksa_compliance.invoice import InvoiceMode
from ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields import (
    _get_invoice_type,
    is_zerone_cash_customer,
)
from ksa_compliance.zerone_test_support import ZeroneSiteTestCase

WALK_IN = 'ZR868 Walk-in'
FIELD = 'zerone_cash_customer'


def _company_meta(has_field):
    """frappe.get_meta with the Company's has_field answered by has_field(name, real); every other doctype as is."""
    get_meta = frappe.get_meta

    def meta(doctype, *args, **kwargs):
        real = get_meta(doctype, *args, **kwargs)
        if doctype != 'Company':
            return real
        stand_in = mock.Mock(wraps=real)
        stand_in.has_field.side_effect = lambda name: has_field(name, real)
        return stand_in

    return mock.patch.object(frappe, 'get_meta', meta)


class TestZeroneCashCustomer(ZeroneSiteTestCase):
    def setUp(self):
        super().setUp()
        companies = frappe.get_all('Company', pluck='name', order_by='creation asc', limit=1)
        if frappe.get_meta('Company').has_field(FIELD) and companies:
            self.company = companies[0]
            frappe.db.set_value('Company', self.company, FIELD, WALK_IN, update_modified=False)
            return
        self.company = 'ZR868 Company'
        self._stand_in_for_zerone_business()

    def _stand_in_for_zerone_business(self):
        """The Company has the field and this company's mark is WALK_IN; every other read goes to the site."""
        get_value = frappe.db.get_value

        def value(doctype, filters=None, fieldname='name', *args, **kwargs):
            if (doctype, filters, fieldname) == ('Company', self.company, FIELD):
                return WALK_IN
            return get_value(doctype, filters, fieldname, *args, **kwargs)

        patches = (
            _company_meta(lambda name, real: name == FIELD or real.has_field(name)),
            mock.patch.object(frappe.db, 'get_value', value),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def settings(self, mode):
        return frappe._dict(company=self.company, invoice_mode=mode)

    def test_the_cash_customer_is_simplified_in_every_mode(self):
        walk_in = frappe._dict(name=WALK_IN)
        for mode in InvoiceMode:
            with self.subTest(mode=mode):
                self.assertTrue(is_zerone_cash_customer(self.settings(mode), walk_in))
                self.assertEqual(_get_invoice_type(self.settings(mode), walk_in), 'Simplified')

    def test_another_customer_follows_the_company_mode(self):
        other = frappe._dict(name='ZR868 Company customer')
        self.assertFalse(is_zerone_cash_customer(self.settings(InvoiceMode.Standard), other))
        self.assertEqual(_get_invoice_type(self.settings(InvoiceMode.Standard), other), 'Standard')
        self.assertFalse(is_zerone_cash_customer(self.settings(InvoiceMode.Standard), None))


class TestWithoutZeroneBusiness(ZeroneSiteTestCase):
    """A site without zerone_business has no mark: the cash-customer rule never fires and the company's mode decides."""

    def test_no_field_means_no_cash_customer(self):
        settings = frappe._dict(company='ZR868 Company', invoice_mode=InvoiceMode.Standard)
        walk_in = frappe._dict(name=WALK_IN)
        get_value = frappe.db.get_value

        def value(doctype, filters=None, fieldname='name', *args, **kwargs):
            # Were the mark read despite the missing field, it would name the walk-in customer: only the meta's
            # answer may keep the rule from firing, on a site with or without the column.
            if (doctype, filters, fieldname) == ('Company', settings.company, FIELD):
                return WALK_IN
            return get_value(doctype, filters, fieldname, *args, **kwargs)

        with (
            _company_meta(lambda name, real: name != FIELD and real.has_field(name)),
            mock.patch.object(frappe.db, 'get_value', value),
        ):
            self.assertFalse(is_zerone_cash_customer(settings, walk_in))
            self.assertEqual(_get_invoice_type(settings, walk_in), 'Standard')
