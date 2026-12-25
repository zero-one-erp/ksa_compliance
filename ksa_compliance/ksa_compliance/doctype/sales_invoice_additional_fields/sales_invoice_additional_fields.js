// Copyright (c) 2024, Lavaloon and contributors
// For license information, please see license.txt

frappe.ui.form.on("Sales Invoice Additional Fields", {
    refresh: function (frm) {
        if (frm.doc.integration_status === 'Rejected' && !frm.doc.precomputed_invoice && frm.doc.is_latest) {
            frm.add_custom_button(__('Fix Rejection'), () => fix_rejection(frm), null, 'primary');
        }
        // ZR-960: a cleared standard invoice whose cleared copy from ZATCA is not kept
        if (frm.doc.cleared_copy === 'Cleared copy missing') {
            frm.set_intro(__("ZATCA's cleared copy of this standard invoice is not kept (ZATCA already had it from an earlier send, or its answer had no usable copy). Until it is, the print shows the QR signed here, not the QR ZATCA stamped. See the Error Log."), 'red');
        }
    },
    download_xml: function (frm) {
        window.open("/api/method/ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields.download_xml?id=" + frm.doc.name);
    },
    download_zatca_pdf: async function (frm) {
        await frappe.call({
            method: 'ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields.check_pdf_a3b_support',
            args: {
                id: frm.doc.name,
            }
        })
        let fields = [
            {
                label: 'Print Format',
                fieldname: 'print_format',
                fieldtype: 'Link',
                options: 'Print Format',
                reqd: 1,
            },
            {
                label: 'Language',
                fieldname: 'lang',
                fieldtype: 'Link',
                options: 'Language',
                reqd: 1,
            }
        ];
        frappe.prompt(fields, values => {
            let print_format = values.print_format,
                lang = values.lang
            window.location.assign("/api/method/ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields.download_zatca_pdf?id=" + frm.doc.name + "&print_format=" + print_format + "&lang=" + lang);
        })
    }
});

async function fix_rejection(frm) {
    let invoice_link = `<a target="_blank" href="${frappe.router.make_url(['Form', 'Sales Invoice', frm.doc.sales_invoice])}">${frm.doc.sales_invoice}</a>`
    let message = __("<p>This will create a new Sales Invoice Additional Fields document for the invoice '{0}' and " +
        "submit it to ZATCA. <strong>Make sure you have updated any bad configuration that lead to the initial rejection</strong>.</p>" +
        "<p>Do you want to proceed?</p>", [invoice_link])
    const fix = async (return_reason) => {
        await frappe.call({
            freeze: true,
            freeze_message: __('Please wait...'),
            method: "ksa_compliance.ksa_compliance.doctype.sales_invoice_additional_fields.sales_invoice_additional_fields.fix_rejection",
            args: {
                id: frm.doc.name,
                return_reason,
            },
        });
        // Reload the document to update the 'Is Latest' flag and hide the fix rejection button if we successfully
        // created a new SIAF
        frm.reload_doc();
    };
    // A credit or debit note that went out without its reason: ask for it, or ZATCA rejects the new one too
    if (await note_without_reason(frm.doc.invoice_doctype, frm.doc.sales_invoice)) {
        frappe.prompt([
            {fieldname: 'message', fieldtype: 'HTML', options: message},
            {fieldname: 'return_reason', fieldtype: 'Data', label: __('Return/Debit Reason'), length: 140, reqd: 1},
        ], values => fix(values.return_reason), __('Fix Rejection'));
        return;
    }
    frappe.confirm(message, () => fix(), () => {
    });
}

async function note_without_reason(doctype, name) {
    if (!['Sales Invoice', 'POS Invoice'].includes(doctype)) return false;
    const fields = ['is_return', 'custom_return_reason'].concat(doctype === 'Sales Invoice' ? ['is_debit_note'] : []);
    const note = (await frappe.db.get_value(doctype, name, fields)).message || {};
    return Boolean((note.is_return || note.is_debit_note) && !(note.custom_return_reason || '').trim());
}