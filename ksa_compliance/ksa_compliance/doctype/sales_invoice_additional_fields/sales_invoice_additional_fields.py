# Copyright (c) 2024, Lavaloon and contributors
# For license information, please see license.txt
from __future__ import annotations

import base64
import html
import uuid
from io import BytesIO
from typing import cast, Optional, Literal

import frappe
import frappe.utils.background_jobs
import pyqrcode
from erpnext.accounts.doctype.payment_entry.payment_entry import PaymentEntry
from erpnext.accounts.doctype.pos_invoice.pos_invoice import POSInvoice
from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice
from erpnext.selling.doctype.customer.customer import Customer
from frappe import _
from frappe.contacts.doctype.address.address import Address
from frappe.core.doctype.file.file import File
from frappe.model.document import Document
from frappe.translate import print_language
from frappe.utils import cint, flt, now_datetime, get_link_to_form, strip, get_url
from frappe.utils.pdf import get_file_data_from_writer
from pypdf import PdfWriter
from result import is_err, Result, Err, Ok

from ksa_compliance import SALES_INVOICE_CODE, DEBIT_NOTE_CODE, CREDIT_NOTE_CODE, PREPAYMENT_INVOICE_CODE
from ksa_compliance import logger, openings
from ksa_compliance import zatca_api as api
from ksa_compliance import zatca_cleared_copy as cleared_copy
from ksa_compliance import zatca_cli as cli
from ksa_compliance import zatca_sending_rules
from ksa_compliance.generate_xml import generate_xml_file
from ksa_compliance.invoice import InvoiceMode, InvoiceType
from ksa_compliance.ksa_compliance.doctype.zatca_business_settings.zatca_business_settings import ZATCABusinessSettings
from ksa_compliance.ksa_compliance.doctype.zatca_egs.zatca_egs import ZATCAEGS
from ksa_compliance.ksa_compliance.doctype.zatca_integration_log.zatca_integration_log import ZATCAIntegrationLog
from ksa_compliance.ksa_compliance.doctype.zatca_precomputed_invoice.zatca_precomputed_invoice import (
    ZATCAPrecomputedInvoice,
)
from ksa_compliance.output_models.e_invoice_output_model import Einvoice
from ksa_compliance.output_models.service import get_right_fieldname
from ksa_compliance.return_reason import supply as supply_return_reason
from ksa_compliance import log_safety
from ksa_compliance.throw import fthrow
from ksa_compliance.translation import ft
from ksa_compliance.zatca_api import ReportOrClearInvoiceError, ReportOrClearInvoiceResult, ZatcaSendMode
from ksa_compliance.zatca_cli import convert_to_pdf_a3_b, check_pdfa3b_support_or_throw

# These are the possible statuses resulting from a submission to ZATCA. Note that this is a subset of
# [SalesInvoiceAdditionalFields.integration_status]
ZatcaIntegrationStatus = Literal[
    'Resend', 'Accepted with warnings', 'Accepted', 'Rejected', 'Clearance switched off', 'Duplicate'
]


class SalesInvoiceAdditionalFields(Document):
    # begin: auto-generated types
    # This code is auto-generated. Do not modify anything in this block.

    from typing import TYPE_CHECKING

    if TYPE_CHECKING:
        from frappe.types import DF
        from ksa_compliance.ksa_compliance.doctype.additional_seller_ids.additional_seller_ids import (
            AdditionalSellerIDs,
        )

        allow_submit: DF.Check
        allowance_indicator: DF.Check
        allowance_vat_category_code: DF.Data | None
        amended_from: DF.Link | None
        branch: DF.Link | None
        branch_commercial_registration_number: DF.Data | None
        business_settings: DF.Link | None
        buyer_additional_number: DF.Data | None
        buyer_additional_street_name: DF.Data | None
        buyer_building_number: DF.Data | None
        buyer_city: DF.Data | None
        buyer_country_code: DF.Data | None
        buyer_district: DF.Data | None
        buyer_postal_code: DF.Data | None
        buyer_province_state: DF.Data | None
        buyer_street_name: DF.Data | None
        buyer_vat_registration_number: DF.Data | None
        charge_indicator: DF.Check
        charge_vat_category_code: DF.Data | None
        cleared_copy: DF.Literal['', 'Cleared copy kept', 'Cleared copy missing']
        cleared_xml: DF.LongText | None
        cleared_xml_sha256: DF.Data | None
        code_for_allowance_reason: DF.Data | None
        deadline_alert_sent: DF.Check
        fatoora_invoice_discount_amount: DF.Float
        integration_status: DF.Literal[
            '',
            'Ready For Batch',
            'Resend',
            'Corrected',
            'Accepted with warnings',
            'Accepted',
            'Rejected',
            'Clearance switched off',
            'Duplicate',
        ]
        invoice_counter: DF.Int
        invoice_doctype: DF.Literal['Sales Invoice', 'POS Invoice', 'Payment Entry']
        invoice_hash: DF.Data | None
        invoice_line_allowance_reason: DF.Data | None
        invoice_line_allowance_reason_code: DF.Data | None
        invoice_line_charge_amount: DF.Float
        invoice_line_charge_base_amount: DF.Float
        invoice_line_charge_base_amount_reason: DF.Data | None
        invoice_line_charge_base_amount_reason_code: DF.Data | None
        invoice_line_charge_indicator: DF.Data | None
        invoice_line_charge_percentage: DF.Percent
        invoice_type_code: DF.Data | None
        invoice_type_transaction: DF.Data | None
        invoice_xml: DF.LongText | None
        is_latest: DF.Check
        last_attempt: DF.Datetime | None
        other_buyer_ids: DF.Table[AdditionalSellerIDs]
        payment_means_type_code: DF.Data | None
        precomputed: DF.Check
        precomputed_invoice: DF.Link | None
        prepayment_id: DF.Data | None
        prepayment_issue_date: DF.Date | None
        prepayment_issue_time: DF.Data | None
        prepayment_type_code: DF.Data | None
        prepayment_uuid: DF.Data | None
        prepayment_vat_category_tax_amount: DF.Float
        prepayment_vat_category_taxable_amount: DF.Float
        previous_invoice_hash: DF.Data | None
        qr_code: DF.SmallText | None
        reason_for_allowance: DF.Data | None
        reason_for_charge: DF.Data | None
        reason_for_charge_code: DF.Data | None
        sales_invoice: DF.DynamicLink
        sum_of_charges: DF.Float
        supply_end_date: DF.Data | None
        tax_currency: DF.Data | None
        uuid: DF.Data | None
        validation_errors: DF.SmallText | None
        validation_messages: DF.SmallText | None
        vat_exemption_reason_code: DF.Data | None
        vat_exemption_reason_text: DF.SmallText | None
    # end: auto-generated types

    send_mode: ZatcaSendMode = ZatcaSendMode.Production

    @staticmethod
    def create_for_invoice(
        invoice_id: str, doctype: Literal['Sales Invoice', 'POS Invoice', 'Payment Entry']
    ) -> 'SalesInvoiceAdditionalFields':
        doc = cast(SalesInvoiceAdditionalFields, frappe.new_doc('Sales Invoice Additional Fields'))
        # We do not expect people to create SIAF manually, so nobody has permission to create one
        doc.flags.ignore_permissions = True
        doc.invoice_doctype = doctype
        doc.sales_invoice = invoice_id
        return doc

    def use_unit(self, settings: ZATCABusinessSettings) -> None:
        """Signs with, and stores, this unit (the one the caller resolved, or the compliance checks' own)."""
        self.business_settings = settings.name
        self.flags.zatca_unit = settings

    def _signing_unit(self, company: Optional[str] = None) -> Optional[ZATCABusinessSettings]:
        """The unit given by use_unit, else the one stored or chosen for the invoice (zatca_unit), else the
        company's; stored on the document, so every later step reads the same unit. A given unit must be of
        `company` (the invoice's), when that is passed."""
        settings = self.flags.get('zatca_unit')
        if settings is None and self.business_settings:
            settings = cast(ZATCABusinessSettings, frappe.get_doc('ZATCA Business Settings', self.business_settings))
            if settings.status != 'Active':
                fthrow(_('The ZATCA unit {0} is not active, so it cannot sign {1}.').format(
                    settings.name, self.sales_invoice))
        if settings is not None and company and settings.company != company:
            fthrow(_('The ZATCA unit {0} is not of the company of {1}.').format(settings.name, self.sales_invoice))
        if settings is None:
            settings = ZATCABusinessSettings.for_invoice(self.sales_invoice, self.invoice_doctype)
        if settings:
            self.use_unit(settings)
        return settings

    @property
    def is_compliance_mode(self) -> bool:
        return self.send_mode == ZatcaSendMode.Compliance

    def use_precomputed_invoice(self, precomputed_invoice: ZATCAPrecomputedInvoice):
        self.precomputed = True
        self.precomputed_invoice = precomputed_invoice.name
        self.invoice_counter = int(precomputed_invoice.invoice_counter)
        self.uuid = precomputed_invoice.invoice_uuid
        self.previous_invoice_hash = precomputed_invoice.previous_invoice_hash
        self.invoice_hash = precomputed_invoice.invoice_hash
        self.invoice_qr = precomputed_invoice.invoice_qr
        self.invoice_xml = precomputed_invoice.invoice_xml

    def before_insert(self):
        openings.refuse_record(self.invoice_doctype, self.sales_invoice)
        self.integration_status = 'Ready For Batch'
        self.is_latest = True
        # Mark any pre-existing sales invoice additional fields as no longer being latest: those of the same document
        # only, since a POS Invoice and a Sales Invoice can carry the same name.
        frappe.db.set_value('Sales Invoice Additional Fields',
                            {'sales_invoice': self.sales_invoice, 'invoice_doctype': self.invoice_doctype}, 'is_latest', 0)

        if self.precomputed:
            # A device computed the XML; the type still decides how it is sent (a standard one is cleared at once),
            # which the report's type filter and the 24 hour alert read too
            self.invoice_type_transaction = self._precomputed_invoice_type_transaction()
            return

        sales_invoice = cast(
            SalesInvoice | POSInvoice | PaymentEntry, frappe.get_doc(self.invoice_doctype, self.sales_invoice)
        )
        settings = self._signing_unit(sales_invoice.company)
        if not settings:
            fthrow(f'Missing ZATCA business settings for sales invoice: {self.sales_invoice}')
        _refuse_discount_after_vat(sales_invoice)
        is_export = _check_invoice_for_export(sales_invoice)
        self.uuid = str(uuid.uuid4())
        self.tax_currency = 'SAR'  # Review: Set as "SAR" as a default tax currency value

        buyer_doc = self._get_buyer_doc(sales_invoice)
        invoice_type = _get_invoice_type(settings, buyer_doc)
        self._set_buyer_details(buyer_doc, invoice_type, sales_invoice)
        self.sum_of_charges = self._compute_sum_of_charges(sales_invoice.taxes)
        self.invoice_type_transaction = _get_invoice_type_transaction(invoice_type, is_export)
        self.invoice_type_code = self._get_invoice_type_code(sales_invoice)
        self.payment_means_type_code = self._get_payment_means_type_code(sales_invoice)

        if settings.enable_branch_configuration:
            self._set_branch_details(sales_invoice)

        self._prepare_for_zatca(settings, invoice_type)

    def _precomputed_invoice_type_transaction(self) -> Optional[str]:
        """The type a device-computed invoice was signed as (InvoiceTypeCode/@name in its XML), else the one the
        business settings and buyer give, as for an invoice computed here."""
        from ksa_compliance.zatca_sending_rules import transaction_from_xml

        from_xml = transaction_from_xml(self.invoice_xml)
        if from_xml:
            return from_xml
        try:
            settings = self._signing_unit()
            if not settings:
                return None
            invoice = cast(
                SalesInvoice | POSInvoice | PaymentEntry, frappe.get_doc(self.invoice_doctype, self.sales_invoice)
            )
            invoice_type = _get_invoice_type(settings, self._get_buyer_doc(invoice))
            return _get_invoice_type_transaction(invoice_type, _check_invoice_for_export(invoice))
        except Exception:
            logger.warning(f'Could not tell the invoice type of precomputed {self.sales_invoice}', exc_info=True)
            return None

    def _prepare_for_zatca(self, settings: ZATCABusinessSettings, invoice_type: InvoiceType):
        counting_settings_id, pre_invoice_counter, pre_invoice_hash = frappe.db.get_values(
            'ZATCA Invoice Counting Settings',
            {'business_settings_reference': settings.name},
            ['name', 'invoice_counter', 'previous_invoice_hash'],
            for_update=True,
        )[0]

        self.invoice_counter = pre_invoice_counter + 1
        self.previous_invoice_hash = pre_invoice_hash

        einvoice = Einvoice(sales_invoice_additional_fields_doc=self, invoice_type=invoice_type)

        cert_path = settings.compliance_cert_path if self.is_compliance_mode else settings.cert_path
        invoice_xml = generate_xml_file(einvoice.result)
        result = cli.sign_invoice(
            settings.zatca_cli_path, settings.java_home, invoice_xml, cert_path, settings.private_key_path
        )

        if settings.validate_generated_xml and not self.is_compliance_mode:
            validation_result = cli.validate_invoice(
                settings.zatca_cli_path,
                settings.java_home,
                result.signed_invoice_path,
                settings.cert_path,
                self.previous_invoice_hash,
            )
            self.validation_messages = '\n'.join(validation_result.messages)
            self.validation_errors = '\n'.join(validation_result.errors_and_warnings)
            if validation_result.details:
                logger.info(f'Validation Errors: {validation_result.details.errors}')
                logger.info(f'Validation Warnings: {validation_result.details.warnings}')

                # In theory, we shouldn't have an invalid result without errors/warnings, but just in case an unknown
                # error occurs that isn't captured
                is_invalid = (
                    (not validation_result.details.is_valid)
                    or validation_result.details.errors
                    or validation_result.details.warnings
                )
                if settings.block_invoice_on_invalid_xml and is_invalid:
                    html_message = ''
                    text_message = ''
                    if validation_result.details.errors:
                        text_message += ft('Errors') + '\n'
                        html_message += f'<h4>{ft("Errors")}</h4>'
                        html_message += '<ul>'
                        for code, problem in validation_result.details.errors.items():
                            html_message += f'<li><b>{html.escape(code)}</b>: {html.escape(problem)}</li>'
                            text_message += f'{code}: {problem}\n'
                        html_message += '</ul>'

                    if validation_result.details.warnings:
                        text_message += ft('Warnings') + '\n'
                        html_message += f'<h4>{ft("Warnings")}</h4>'
                        html_message += '<ul>'
                        for code, warning in validation_result.details.warnings.items():
                            html_message += f'<li><b>{html.escape(code)}</b>: {html.escape(warning)}</li>'
                            text_message += f'{code}: {warning}\n'
                        html_message += '</ul>'

                    frappe.log_error(
                        title=ft('ZATCA Validation Error'),
                        # The XML's size and hash, never the XML: the invoice is not copied into the log (ZR-2713)
                        message=text_message + '\n\nInvoice XML: ' + log_safety.text_summary(invoice_xml),
                        reference_doctype=self.invoice_doctype,
                        reference_name=self.sales_invoice,
                    )
                    fthrow(title=ft('ZATCA Validation Error'), msg=html_message)

        self.invoice_hash = result.invoice_hash
        self.qr_code = result.qr_code
        self.invoice_xml = result.signed_invoice_xml

        # To update counting settings data
        logger.info(
            f'Changing invoice counter, hash from: {pre_invoice_counter}, {pre_invoice_hash} -> '
            f'{self.invoice_counter}, {self.invoice_hash}'
        )
        frappe.db.set_value(
            'ZATCA Invoice Counting Settings',
            counting_settings_id,
            {'invoice_counter': self.invoice_counter, 'previous_invoice_hash': self.invoice_hash},
        )

    def submit_to_zatca(self) -> Result[str, str]:
        # The unit that signed it: the one it was just made with, else the one stored on the invoice (zatca_unit)
        settings = self.flags.get('zatca_unit') or ZATCABusinessSettings.for_invoice(
            self.sales_invoice, self.invoice_doctype
        )
        if not settings:
            return Err(f'Missing ZATCA business settings for sales invoice: {self.sales_invoice}')

        inv_doc = cast(
            SalesInvoice | POSInvoice | PaymentEntry, frappe.get_doc(self.invoice_doctype, self.sales_invoice)
        )
        buyer_doc = self._get_buyer_doc(inv_doc)
        invoice_type = _get_invoice_type(settings, buyer_doc)
        signed_xml = self.get_signed_xml()
        if not signed_xml:
            return Err(_('Could not find signed XML'))

        if self.precomputed_invoice:
            device_id = frappe.db.get_value('ZATCA Precomputed Invoice', self.precomputed_invoice, 'device_id')
            egs = ZATCAEGS.for_device(device_id)
            if not egs:
                return Err(f"Could not find a ZATCA EGS for device '{device_id}'")

            token = egs.production_security_token
            secret = egs.get_password('production_secret') if egs.production_secret else ''
        else:
            token = settings.security_token if self.is_compliance_mode else settings.production_security_token
            secret = settings.get_password('secret' if self.is_compliance_mode else 'production_secret')

        if not token or not secret:
            return Err(f'Missing ZATCA token/secret for {self.name}')

        integration_status = self._send_xml_via_api(
            signed_xml, self.invoice_hash, invoice_type, settings.fatoora_server_url, token, secret
        )
        if self.flags.get('commit_zatca_answer'):
            # ZATCA has answered: its answer (the status and the integration log inserted above) is committed now, so
            # a failing save() or submit() below cannot roll it back and a later run cannot send the invoice again.
            # Only the locked send path asks for this; the compliance checks run inside a transaction rolled back.
            frappe.db.set_value(
                self.doctype,
                self.name,
                {
                    'integration_status': self.integration_status,
                    'last_attempt': self.last_attempt,
                    **self._cleared_copy_values(),
                },
                update_modified=False,
            )
            frappe.db.commit()

        # Regardless of what happened, save the side effects of the API call.
        # Background jobs run as the invoice submitter; they often lack Write/Submit
        # on this DocType while still being allowed to post Sales Invoice.
        self.save(ignore_permissions=True)

        # Resend means we keep ourselves as draft to be picked up by the next run of the background job. A refused
        # certificate or secret (401/403) is logged under its own title: it needs an admin, not just time.
        if integration_status == 'Resend':
            title, message = zatca_sending_rules.resend_log(
                self.flags.get('zatca_http_status_code'), self.sales_invoice, self.name
            )
            frappe.log_error(title=title, message=message)
        else:
            # Any case other than resend is submitted
            self.allow_submit = 1
            # Document.submit() takes no kwargs in this Frappe version; use flags
            # so the inner save() skips permission checks (same as save(ignore_permissions=True)).
            self.flags.ignore_permissions = True
            self.submit()

        return Ok(f'Invoice sent to ZATCA. Integration status: {integration_status}')

    def before_submit(self):
        if not self.allow_submit:
            sync_invoices_url = get_url(uri='/app/e-invoicing-sync')
            sync_invoices_page = f'<a href="{sync_invoices_url}">{ft("Sync Invoices Page")}</a>'
            fthrow(
                msg=ft(
                    'You cannot submit SIAF manually; if you want to resubmit it to ZATCA use $sync_invoices_page',
                    sync_invoices_page=sync_invoices_page,
                ),
                title=ft('Validation Error'),
            )

    def _get_invoice_type_code(self, invoice_doc: SalesInvoice | POSInvoice | PaymentEntry) -> str:
        # POSInvoice doesn't have an is_debit_note field
        if invoice_doc.doctype == 'Payment Entry' and invoice_doc.custom_prepayment_invoice:
            return str(PREPAYMENT_INVOICE_CODE)
        if invoice_doc.doctype == 'Sales Invoice' and invoice_doc.is_debit_note:
            return str(DEBIT_NOTE_CODE)
        if invoice_doc.is_return:
            return str(CREDIT_NOTE_CODE)
        return str(SALES_INVOICE_CODE)

    def _get_payment_means_type_code(self, invoice: SalesInvoice | POSInvoice | PaymentEntry) -> Optional[str]:
        if invoice.doctype == 'Payment Entry':
            return frappe.get_value('Mode of Payment', invoice.mode_of_payment, 'custom_zatca_payment_means_code')

        # An invoice can have multiple modes of payment, but we currently only support one. Therefore, we retrieve the
        # first one if any
        if not invoice.payments:
            return None
        mode_of_payment = invoice.payments[0].mode_of_payment
        return frappe.get_value('Mode of Payment', mode_of_payment, 'custom_zatca_payment_means_code')

    def _get_buyer_doc(
        self,
        sales_invoice: SalesInvoice | POSInvoice | PaymentEntry = None,
    ) -> Customer:
        if sales_invoice.doctype == 'Payment Entry':
            customer_name = sales_invoice.party
        else:
            customer_name = sales_invoice.customer
        return cast(Customer, frappe.get_doc('Customer', customer_name))

    def _set_buyer_details(
        self,
        customer: Customer,
        invoice_type: InvoiceType,
        invoice: SalesInvoice | POSInvoice | PaymentEntry,
    ):
        self.buyer_vat_registration_number = customer.get('custom_vat_registration_number')
        _is_b2b_customer = invoice_type == 'Standard'

        if invoice.doctype == 'Payment Entry':
            # Payment Entry: retain existing Customer-master address lookup. A customer with neither a primary nor a
            # linked address leaves it unset, which a simplified (B2C) document allows.
            address_name = None
            if customer.customer_primary_address:
                address_name = customer.customer_primary_address
            else:
                address = frappe.db.get_all(
                    'Dynamic Link',
                    {
                        'parenttype': 'Address',
                        'parentfield': 'links',
                        'link_doctype': 'Customer',
                        'link_name': customer.name,
                    },
                    pluck='parent',
                )
                if address:
                    address_name = address[0]

            if not address_name and _is_b2b_customer:
                customer_form = frappe.utils.get_link_to_form('Customer', customer.name)
                fthrow(
                    ft(
                        'Customer address is mandatory for B2B transactions; Please set a customer address for B2B customer $customer.',
                        customer=customer_form,
                    ),
                    title=ft('Address Not Found Error'),
                )
        else:
            # Sales Invoice / POS Invoice: always use the billing address set on the invoice
            address_name = invoice.get('customer_address')

            if not address_name and _is_b2b_customer:
                invoice_form = frappe.utils.get_link_to_form(invoice.doctype, invoice.name)
                fthrow(
                    ft(
                        'Billing address is mandatory for B2B transactions; '
                        'Please set the Billing Address on invoice $invoice.',
                        invoice=invoice_form,
                    ),
                    title=ft('Address Not Found Error'),
                )

        if address_name:
            address_doc = cast(Address, frappe.get_doc('Address', address_name))
            self._set_buyer_address(address_doc, _is_b2b_customer)

        for item in customer.get('custom_additional_ids'):
            if strip(item.value):
                self.append(
                    'other_buyer_ids', {'type_name': item.type_name, 'type_code': item.type_code, 'value': item.value}
                )

    def _set_buyer_address(self, address: Address, validate: bool = False):
        if validate:
            self.validate_buyer_address(address)
        self.buyer_additional_number = 'not available for now'
        self.buyer_street_name = address.address_line1
        self.buyer_additional_street_name = address.address_line2
        self.buyer_building_number = address.get('custom_building_number')
        self.buyer_city = address.city
        self.buyer_postal_code = address.pincode
        self.buyer_district = address.get('custom_area')
        self.buyer_province_state = address.state
        self.buyer_country_code = frappe.get_value('Country', address.country, 'code')

    def _send_xml_via_api(
        self, invoice_xml: str, invoice_hash: str, invoice_type: InvoiceType, server_url: str, token: str, secret: str
    ) -> ZatcaIntegrationStatus:
        if invoice_type == 'Standard':
            result, status_code = api.clear_invoice(
                server=server_url,
                invoice_xml=invoice_xml,
                invoice_uuid=self.uuid,
                invoice_hash=invoice_hash,
                security_token=token,
                secret=secret,
                mode=self.send_mode,
            )
        else:
            result, status_code = api.report_invoice(
                server=server_url,
                invoice_xml=invoice_xml,
                invoice_uuid=self.uuid,
                invoice_hash=invoice_hash,
                security_token=token,
                secret=secret,
                mode=self.send_mode,
            )

        status = ''
        cleared_invoice = None
        integration_status = _get_integration_status(status_code)
        if is_err(result):
            # The IDE gets confused resolving types, so we help it along
            error = cast(ReportOrClearInvoiceError, result.err_value)
            zatca_message = error.response or error.error
        else:
            value = cast(ReportOrClearInvoiceResult, result.ok_value)
            zatca_message = value.raw_response
            status = value.status
            cleared_invoice = value.cleared_invoice

        self._add_integration_log_document(
            zatca_message=zatca_message,
            integration_status=integration_status,
            zatca_status=status,
            status_code=status_code,
        )
        self.integration_status = integration_status
        if invoice_type == 'Standard' and not self.is_compliance_mode:
            self._keep_cleared_copy(integration_status, zatca_message, cleared_invoice)
        self.last_attempt = now_datetime()
        # Kept for the caller: a Resend after 401/403 (refused certificate or secret) is reported apart
        self.flags.zatca_http_status_code = status_code
        return integration_status

    def _keep_cleared_copy(
        self, integration_status: str, zatca_message: Optional[str], cleared_invoice: Optional[str]
    ) -> None:
        """ZR-960: ZATCA's cleared copy of a standard invoice is the invoice in law. It is kept once, as received, with
        its fingerprint, when its UUID and invoice number are those of the XML sent. A copy this record already holds
        is kept only when it still passes the same checks. When this answer has none (a Duplicate after a lost answer,
        or an answer without a usable copy), the record's earlier answers are searched; when none has it, the record
        is marked missing and an Error Log names the invoice for follow-up."""
        if integration_status not in cleared_copy.CLEARED_STATUSES:
            return
        expected_id = cleared_copy.invoice_id(self.get_signed_xml())
        if self.cleared_xml:
            held, _held_reason = cleared_copy.check(self.cleared_xml.encode('utf-8'), self.uuid, expected_id)
            if held is not None and cleared_copy.matches(self.cleared_xml, self.cleared_xml_sha256):
                return
            logger.warning(f'{self.name} held a cleared copy that fails its checks; it is not kept')
            self.cleared_xml = self.cleared_xml_sha256 = None
        if cleared_invoice:
            xml, reason = cleared_copy.decode(cleared_invoice, self.uuid, expected_id)
        else:
            xml, reason = cleared_copy.copy_from_answer(zatca_message, self.uuid, expected_id)
        if xml is None:
            xml, _earlier_reason = cleared_copy.first_copy(logged_answers(self.name), self.uuid, expected_id)
        if xml is None:
            self.cleared_copy = cleared_copy.MISSING
            self.flags.cleared_copy_written = self._cleared_copy_state()
            frappe.log_error(
                title=ft('ZATCA Cleared Copy Missing'),
                message=ft(
                    'ZATCA cleared $invoice ($record, $status) but its cleared copy is not kept: $reason. Until it '
                    'is, the print shows the QR signed here, not the QR ZATCA stamped.',
                    invoice=self.sales_invoice,
                    record=self.name,
                    status=_(integration_status),
                    reason=_(reason),
                ),
                reference_doctype=self.invoice_doctype,
                reference_name=self.sales_invoice,
            )
            return
        self.cleared_xml = xml
        self.cleared_xml_sha256 = cleared_copy.fingerprint(xml)
        self.cleared_copy = cleared_copy.KEPT
        # The only values a save may bring for the cleared copy (validate)
        self.flags.cleared_copy_written = self._cleared_copy_state()

    def _cleared_copy_state(self, doc: Optional[Document] = None) -> tuple:
        doc = doc or self
        return tuple(doc.get(field) or '' for field in ('cleared_copy', 'cleared_xml', 'cleared_xml_sha256'))

    def _cleared_copy_values(self) -> dict:
        if not self.cleared_copy:
            return {}
        return {
            'cleared_copy': self.cleared_copy,
            'cleared_xml': self.cleared_xml,
            'cleared_xml_sha256': self.cleared_xml_sha256,
        }

    def validate(self):
        self._refuse_changing_the_cleared_copy()

    def _refuse_changing_the_cleared_copy(self) -> None:
        """The cleared copy fields change through a save only to what _keep_cleared_copy wrote on this document (it
        checks the copy against the invoice sent). Any other insert or save that sets, replaces or clears them is
        refused; a submitted record is refused by Frappe as well (the fields are not allow_on_submit). The other db
        writes are the send path's early commit of those same values and the backfill patch (blank records only)."""
        before = self.get_doc_before_save()
        old = self._cleared_copy_state(before) if before else ('', '', '')
        new = self._cleared_copy_state()
        if new == old or new == self.flags.get('cleared_copy_written'):
            return
        fthrow(
            ft(
                "ZATCA's cleared copy of $invoice is kept as received and cannot be changed",
                invoice=self.sales_invoice,
            ),
            title=ft('This Action Is Not Allowed'),
        )

    def _report_once(self, kind: str, title: str, message: str) -> None:
        """One Error Log per record and kind of trouble, not one per print or download. These run in GET requests (the
        print, the downloads), which Frappe rolls back: the Error Log is a deferred insert (through redis, saved by the
        scheduler whatever the request does), and the mute is set only once it is queued."""
        key = f'ksa_compliance:cleared_copy:{kind}:{self.name}'
        if frappe.cache.get_value(key):
            return
        logger.error(f'Cleared copy of {self.name}: {kind}')
        frappe.log_error(
            title=title,
            message=message,
            reference_doctype=self.invoice_doctype,
            reference_name=self.sales_invoice,
            defer_insert=True,
        )
        frappe.cache.set_value(key, 1, expires_in_sec=7 * 24 * 3600)

    def _holds_a_final_copy(self) -> bool:
        """A held copy is used only on a submitted record marked «Cleared copy kept»: not on a draft (still being
        sent), nor on a record whose state says otherwise."""
        return bool(self.cleared_xml) and self.cleared_copy == cleared_copy.KEPT and self.docstatus == 1

    def get_cleared_xml(self) -> str | None:
        """ZATCA's cleared copy, or None when none is kept. A kept copy that no longer matches its fingerprint is
        never used: it was changed after it was received."""
        if not self._holds_a_final_copy():
            return None
        if not cleared_copy.matches(self.cleared_xml, self.cleared_xml_sha256):
            self._report_once(
                'changed',
                ft('ZATCA Cleared Copy Changed'),
                ft(
                    "ZATCA's cleared copy of $invoice ($record) no longer matches its fingerprint, so it is not used: "
                    'the print shows no QR and its downloads are refused.',
                    invoice=self.sales_invoice,
                    record=self.name,
                ),
            )
            return None
        return self.cleared_xml

    def get_legal_xml(self) -> str | None:
        """The XML that is the invoice in law: ZATCA's cleared copy once kept (a standard invoice), else the XML signed
        here (a simplified invoice, or a standard one whose copy is not kept). None for a copy changed after it was
        received, or held on a record that is not final (_holds_a_final_copy)."""
        if self.cleared_xml:
            return self.get_cleared_xml()
        return self.get_signed_xml()

    @property
    def legal_qr_code(self) -> str | None:
        """The QR a printed invoice carries: the one in ZATCA's cleared copy once kept, else the one signed here. Once a
        copy is kept, only its own QR is printed: a copy changed after it was received, or one without a QR, gives
        none (the print shows its missing QR), never the QR signed here, which is not part of the invoice in law."""
        if not self.cleared_xml:
            return self.qr_code
        xml = self.get_cleared_xml()
        if xml is None:
            return None
        qr = cleared_copy.qr_from_xml(xml)
        if not qr:
            self._report_once(
                'no_qr',
                ft('ZATCA Cleared Copy Has No QR'),
                ft(
                    "ZATCA's cleared copy of $invoice ($record) carries no QR, so the print shows none.",
                    invoice=self.sales_invoice,
                    record=self.name,
                ),
            )
        return qr

    def _compute_sum_of_charges(self, taxes: list) -> float:
        total = 0.0
        if taxes:
            for item in taxes:
                total = total + item.tax_amount
        return total

    def get_signed_xml(self) -> str | None:
        # We leave the attachment logic below intact for backward compatibility. Sales Invoice Additional Fields created
        # before adding the XML field will have the XML as an attachment instead. We may create a patch to migrate them
        # later
        if self.invoice_xml:
            return self.invoice_xml

        attachments = frappe.get_all(
            'File',
            fields=('name', 'file_name', 'attached_to_name', 'file_url'),
            filters={'attached_to_name': self.name, 'attached_to_doctype': 'Sales Invoice Additional Fields'},
        )
        if not attachments:
            return None

        name: str | None = None
        for attachment in attachments:
            if attachment.file_name and attachment.file_name.endswith('.xml'):
                name = attachment.name
                break

        if not name:
            return None

        file = cast(File, frappe.get_doc('File', name))
        content = file.get_content()
        if isinstance(content, str):
            return content
        return content.decode('utf-8')

    def _add_integration_log_document(
        self, zatca_message: Optional[str], integration_status: str, zatca_status: Optional[str], status_code: int
    ):
        integration_doc = cast(
            ZATCAIntegrationLog,
            frappe.get_doc(
                {
                    'doctype': 'ZATCA Integration Log',
                    'invoice_doctype': self.invoice_doctype,
                    'invoice_reference': self.sales_invoice,
                    'invoice_additional_fields_reference': self.name,
                    'zatca_message': zatca_message,
                    'status': integration_status,
                    'zatca_status': zatca_status,
                    'zatca_http_status_code': status_code,
                }
            ),
        )
        integration_doc.insert(ignore_permissions=True)

    def _set_branch_details(self, invoice: SalesInvoice | POSInvoice | PaymentEntry):
        if invoice.branch:
            self.branch = invoice.branch
            self.branch_commercial_registration_number = frappe.get_value(
                'Additional Seller IDs',
                {
                    'parent': self.branch,
                    'parenttype': 'Branch',
                    'parentfield': 'custom_branch_ids',
                    'type_code': 'CRN',
                },
                'value',
            )

    @property
    def qr_image_src(self) -> str | None:
        # The printed QR (both ZATCA print formats read this): ZATCA's from its cleared copy once kept (ZR-960)
        qr_code = self.legal_qr_code
        if not qr_code:
            return None
        qr = pyqrcode.create(qr_code)
        with BytesIO() as buffer:
            qr.png(buffer, scale=4)
            buffer.seek(0)
            return 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode('utf-8')

    def before_cancel(self) -> None:
        fthrow(
            msg=_('You cannot cancel sales invoice according to ZATCA Regulations.'),
            title=_('This Action Is Not Allowed'),
        )

    @staticmethod
    def validate_buyer_address(address: Address):
        msg_list = []
        if not address.address_line1:
            msg = _('Please set Address Line 1 for customer address.')
            msg_list.append(msg)

        building_number: str | None = address.get('custom_building_number')
        if not building_number:
            msg = _('Please set a building number for customer address.')
            msg_list.append(msg)

        if address.country == 'Saudi Arabia' and building_number and len(building_number) != 4:
            msg = _('Please make sure that building number is 4 digits exactly in customer address.')
            msg_list.append(msg)

        if not address.city:
            msg = _('Please set city for customer address.')
            msg_list.append(msg)

        if address.country == 'Saudi Arabia' and (not address.pincode or len(address.pincode) != 5):
            msg = _('Please make sure that postal code is set and is 5 digits exactly in customer address.')
            msg_list.append(msg)

        if not address.get('custom_area'):
            msg = _('Please set district for customer address.')
            msg_list.append(msg)

        if msg_list:
            msg_list.append(frappe.utils.get_link_to_form('Address', address.name, _('Update Address')))
            message = '<hr>'.join(msg_list)
            fthrow(
                msg=message,
                title=_('Invalid Address Error'),
            )


@frappe.whitelist()
def download_xml(id: str):
    """
    Frappe doesn't know how to display an XML field without escaping it, so we made the field hidden. The only way
    for users to view the XML is to download it through this endpoint
    """
    # ZR-2708: the record itself, so user permissions apply, and the read right on its invoice: the XML is the invoice
    _check_the_record_and_its_invoice(id, 'read')

    siaf = cast(SalesInvoiceAdditionalFields, frappe.get_doc('Sales Invoice Additional Fields', id))
    # The invoice in law: ZATCA's cleared copy once kept (ZR-960), else the signed XML
    xml = _legal_xml_or_throw(siaf)

    # Reference: https://frappeframework.com/docs/user/en/python-api/response
    frappe.response.filename = siaf.name + ('-cleared.xml' if siaf.cleared_xml else '.xml')
    frappe.response.filecontent = xml
    frappe.response.type = 'download'
    frappe.response.display_content_as = 'attachment'


def _check_the_invoice(invoice_doctype: str | None, invoice: str | None, ptype: str) -> None:
    """The right on the invoice a record is for, its user permissions included (ZR-2708, ZR-2711, ZR-2712). The
    record's link to it is dynamic, so a check on the record never sees a user permission on the invoice. Both links
    are required fields: a record missing either is refused, never checked at the doctype level only."""
    if not invoice_doctype or not invoice:
        frappe.throw(_('Not permitted'), frappe.PermissionError)
    frappe.has_permission(invoice_doctype, ptype, doc=invoice, throw=True)


def _check_the_record_and_its_invoice(id: str, ptype: str) -> None:
    frappe.has_permission('Sales Invoice Additional Fields', doc=id, throw=True)
    invoice_doctype, invoice = frappe.db.get_value(
        'Sales Invoice Additional Fields', id, ['invoice_doctype', 'sales_invoice']
    ) or (None, None)
    _check_the_invoice(invoice_doctype, invoice, ptype)


@frappe.whitelist()
def fix_rejection(id: str, return_reason: str | None = None):
    """``return_reason``: for a credit or debit note that has none (return_reason.supply); not read otherwise."""
    frappe.has_permission('Sales Invoice Additional Fields', throw=True)

    siaf = cast(SalesInvoiceAdditionalFields, frappe.get_doc('Sales Invoice Additional Fields', id))
    # ZR-2712: fixing a rejection makes and sends the invoice's e-invoice again, so it needs the right that issued it,
    # on this invoice itself (its user permissions included): submit, as zerone_theme's own gate asks. The read above
    # stays doctype-level: the theme grants it for this one call, and a record-level read would not see that grant.
    _check_the_invoice(siaf.invoice_doctype, siaf.sales_invoice, 'submit')
    if siaf.precomputed_invoice:
        fthrow(ft('Cannot fix rejection for a precomputed invoice from Desk'))

    if not siaf.is_latest:
        fthrow(
            ft(
                'This is not the latest Sales Invoice Additional Fields for invoice $invoice. Please fix '
                'rejection from the latest',
                invoice=siaf.sales_invoice,
            )
        )

    # Only a submitted, rejected document is fixed: on a pending one, a new document would leave the old draft to be
    # reported too (the Desk button shows only for Rejected; this is the server's own check)
    if siaf.docstatus != 1 or siaf.integration_status != 'Rejected':
        fthrow(
            ft(
                'Only a submitted, rejected Sales Invoice Additional Fields can be fixed; this one is $status',
                status=_(siaf.integration_status or 'Draft'),
            )
        )

    settings = ZATCABusinessSettings.for_invoice(siaf.sales_invoice, siaf.invoice_doctype)
    if not settings:
        fthrow(ft('Missing ZATCA business settings for sales invoice: $invoice', invoice=siaf.sales_invoice))

    openings.refuse_record(siaf.invoice_doctype, siaf.sales_invoice)
    supply_return_reason(siaf.invoice_doctype, siaf.sales_invoice, return_reason)

    new_siaf = SalesInvoiceAdditionalFields.create_for_invoice(siaf.sales_invoice, siaf.invoice_doctype)
    # Made again by the unit that made the rejected one (stored on it), not by whatever the company has now
    new_siaf.use_unit(settings)
    new_siaf.insert(ignore_permissions=True)

    from ksa_compliance.zatca_sending_rules import is_standard_transaction, send_on_submit

    if send_on_submit(
        settings.sync_with_zatca,
        is_standard_transaction(new_siaf.invoice_type_transaction),
        paused=bool(cint(settings.sending_paused)),
    ):
        frappe.utils.background_jobs.enqueue(
            'ksa_compliance.zatca_sending.send_pending_job', siaf_name=new_siaf.name, enqueue_after_commit=True
        )

    frappe.msgprint(ft('Created $link', link=get_link_to_form('Sales Invoice Additional Fields', new_siaf.name)))


def logged_answers(siaf_name: str) -> list[str]:
    """ZATCA's answers to one record, as its integration logs keep them, newest first."""
    return frappe.get_all(
        'ZATCA Integration Log',
        filters={'invoice_additional_fields_reference': siaf_name},
        pluck='zatca_message',
        order_by='creation desc',
    )


def _legal_xml_or_throw(siaf: SalesInvoiceAdditionalFields) -> str:
    xml = siaf.get_legal_xml()
    if xml is None and siaf.cleared_xml and not siaf._holds_a_final_copy():
        fthrow(
            ft(
                "ZATCA's cleared copy of $invoice is not final yet (its record is not submitted, or not marked as "
                'kept), so it is not used',
                invoice=siaf.sales_invoice,
            )
        )
    if xml is None and siaf.cleared_xml:
        fthrow(
            ft(
                "ZATCA's cleared copy of $invoice no longer matches its fingerprint, so it is not used",
                invoice=siaf.sales_invoice,
            )
        )
    if xml is None:
        fthrow(_('Could not find signed XML'))
    return xml


def _get_integration_status(code: int) -> ZatcaIntegrationStatus:
    # The map lives with the sending rules so it can be tested off a site: 401/403 (a refused certificate or secret)
    # are Resend, not Rejected (ZR-468); 400 stays Rejected
    return cast(ZatcaIntegrationStatus, zatca_sending_rules.integration_status_for(code))


def _submit_additional_fields(doc: SalesInvoiceAdditionalFields):
    # Kept for jobs enqueued before an upgrade; they go through the locked path by name, like new ones.
    from ksa_compliance.zatca_sending import send_pending

    send_pending(doc.name)


@frappe.whitelist()
def check_pdf_a3b_support(id: str):
    frappe.has_permission('Sales Invoice Additional Fields', throw=True)

    siaf = cast(SalesInvoiceAdditionalFields, frappe.get_doc('Sales Invoice Additional Fields', id))
    settings = ZATCABusinessSettings.for_invoice(siaf.sales_invoice, siaf.invoice_doctype)
    check_pdfa3b_support_or_throw(settings.zatca_cli_path, settings.java_home)


@frappe.whitelist()
def download_zatca_pdf(id: str, print_format: str = 'ZATCA Phase 2 Print Format', lang: str = 'en'):
    # The record itself, so user permissions apply (ZR-2708), not only the doctype-level read right
    frappe.has_permission('Sales Invoice Additional Fields', doc=id, throw=True)

    siaf = cast(SalesInvoiceAdditionalFields, frappe.get_doc('Sales Invoice Additional Fields', id))
    # ZR-2711: the invoice is printed, so the print right on the invoice itself, and as its own doctype
    _check_the_invoice(siaf.invoice_doctype, siaf.sales_invoice, 'print')
    sales_invoice_doc = frappe.get_doc(siaf.invoice_doctype, siaf.sales_invoice)
    settings = ZATCABusinessSettings.for_invoice(siaf.sales_invoice, siaf.invoice_doctype)
    # The PDF/A-3 embeds the invoice in law: ZATCA's cleared copy of a standard invoice once kept (ZR-960)
    xml_content = _legal_xml_or_throw(siaf)
    pdf_writer = PdfWriter()
    pdf_writer.add_metadata(
        {
            '/Author': settings.company,
            '/Title': siaf.sales_invoice,
            '/Subject': siaf.sales_invoice,
        }
    )
    with print_language(lang):
        frappe.get_print(
            siaf.invoice_doctype,
            siaf.sales_invoice,
            print_format,
            doc=sales_invoice_doc,
            as_pdf=True,
            output=pdf_writer,
        )
    pdf_file = get_file_data_from_writer(pdf_writer)

    zatca_pdf_path = convert_to_pdf_a3_b(
        settings.zatca_cli_path, settings.java_home, siaf.sales_invoice, pdf_file, xml_content
    )

    with open(zatca_pdf_path, 'rb') as f:
        pdf_content = f.read()

    frappe.response.filename = f'{siaf.sales_invoice}_a3b.pdf'
    frappe.response.filecontent = pdf_content
    frappe.response.type = 'download'
    frappe.response.display_content_as = 'attachment'


def is_b2b_customer(customer: Customer) -> bool:
    return bool(customer.custom_vat_registration_number) or any(
        [strip(x.value) for x in customer.custom_additional_ids]
    )


@frappe.whitelist()
def get_zatca_integration_status(invoice_id: str, doctype: Literal['Sales Invoice', 'POS Invoice', 'Payment Entry']):
    # ZR-2709: only for whoever may read the invoice itself (its callers are ksa's Sales Invoice and Payment Entry
    # forms, opened by such a user); the status read below needs no right on this record doctype. An invoice that does
    # not exist (a new, unsaved one) and one the user may not read get the same empty answer, with no message, so the
    # answer never tells whether a name exists.
    if doctype not in ('Sales Invoice', 'POS Invoice', 'Payment Entry'):
        frappe.throw(_('Not permitted'), frappe.PermissionError)
    frappe.response['integration_status'] = ''
    if not invoice_id or not frappe.db.exists(doctype, invoice_id):
        return
    if not frappe.has_permission(doctype, 'read', doc=invoice_id):  # without throw: no message either
        return
    integration_status = frappe.db.get_value(
        'Sales Invoice Additional Fields',
        {'sales_invoice': invoice_id, 'invoice_doctype': doctype, 'is_latest': 1},
        'integration_status',
    )

    frappe.response['integration_status'] = integration_status or ''


def _get_invoice_type_transaction(invoice_type: InvoiceType, is_export: bool) -> str:
    result = '0100000' if invoice_type == 'Standard' else '0200000'
    if is_export:
        result = result[:4] + '1' + result[5:]
    return result


def is_zerone_cash_customer(settings: ZATCABusinessSettings, customer: Customer | None) -> bool:
    """ZerOne: the company's cash customer (Company.zerone_cash_customer, set by zerone_business, ZR-868) stands for
    walk-in buyers. It always gets a simplified (B2C) invoice, whatever the company's invoice mode."""
    if not customer or not frappe.get_meta('Company').has_field('zerone_cash_customer'):
        return False
    return frappe.db.get_value('Company', settings.company, 'zerone_cash_customer') == customer.name


def _get_invoice_type(settings: ZATCABusinessSettings, customer: Customer) -> InvoiceType:
    if is_zerone_cash_customer(settings, customer):
        return 'Simplified'

    if settings.invoice_mode == InvoiceMode.Standard:
        return 'Standard'

    if settings.invoice_mode == InvoiceMode.Simplified:
        return 'Simplified'

    if is_b2b_customer(customer):
        return 'Standard'

    return 'Simplified'


def _refuse_discount_after_vat(doc: SalesInvoice | POSInvoice | PaymentEntry) -> None:
    """ERPNext's «Is Cash or Non Trade Discount» comes off the grand total after VAT: 100 + 15 VAT less 10 charges 105,
    while its lines and VAT still say 115. The XML has no place for it, so it would state 115 payable. Every e-invoice
    computed here passes this: an invoice's submit (undone by the refusal) and «Fix Rejection»."""
    if (
        cint(doc.get('is_cash_or_non_trade_discount'))
        and doc.get('apply_discount_on') == 'Grand Total'
        and flt(doc.get('discount_amount'))
    ):
        frappe.throw(
            _(
                'This invoice takes a discount after VAT, so its e-invoice would state a wrong amount to pay. Untick «Is Cash or Non Trade Discount», then submit it again.'
            )
        )


def _check_invoice_for_export(doc: SalesInvoice | POSInvoice | PaymentEntry) -> bool:
    zatca_categories: set[str] = set()

    tax_template_id = doc.get(get_right_fieldname('taxes_and_charges', doc.doctype))
    if tax_template_id:
        tax_category = frappe.db.get_value('Sales Taxes and Charges Template', tax_template_id, 'tax_category')
        if tax_category:
            zatca_categories.add(frappe.db.get_value('Tax Category', tax_category, 'custom_zatca_category'))

    if doc.doctype != 'Payment Entry':
        for item in doc.items:
            if zatca_category := item.get('custom_zatca_item_tax_category'):
                zatca_categories.add(zatca_category)

    if not zatca_categories:
        return False

    export_status = ['Export' in zc for zc in zatca_categories]
    if any(export_status):
        # If any template has an export category, the document is marked for export, and all templates
        # must have an export category
        if not all(export_status):
            fthrow(
                ft(
                    'This document mixes ZATCA tax categories for export of services or goods with non-export categories'
                )
            )

        return True

    return False
