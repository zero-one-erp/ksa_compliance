import frappe


class OpeningDraftsLeft(frappe.ValidationError):
    pass


class OpeningNotAnEInvoice(frappe.ValidationError):
    pass


def kept_from_zatca(doc):
    return False


def refuse_tax_rows(doc, method=None):
    pass


def refuse_drafts(company):
    pass
