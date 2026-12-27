# Overview

This file should contain release notes between tagged versions of the product. Please update this file with your pull
requests so that whoever deploys a given version can file the relevant changes under the corresponding version.

Add changes to the "Unreleased Changes" section. Once you create a version (and tag it), move the unreleased changes
to a section with the version name.

## Unreleased Changes

## ZerOne 0.61.22 — 2026-12-27

For ZerOne 0.5.17: 3 merged pull requests since v0.61.21 (#32, #36, #37). Migrate: Yes, records only: no field, no patch, no DocType. `bench migrate` brings the new text of four standard Print Formats (ZATCA Phase 1 and Phase 2, each with its POS Invoice twin).

- fix(zatca): **a Phase 2 invoice declares a delivery or service charge as a charge, not as VAT** (D-20261224-904,
  numbered by Hesham, registration pending): its XML stated ERPNext's one total of taxes and charges as the VAT, so goods
  of 75.00 with a delivery of 10.00 and 12.75 of VAT said 22.75 over a breakdown of 11.25, which ZATCA refuses
  (BR-CO-14); a service of 10% without VAT it takes with a warning, with the service declared as VAT. Such a row is now a
  charge on the document (BG-21) under its own name, taxed as the goods it comes with: it stands in the total before VAT
  and in its breakdown. Its VAT is what ERPNext took on it, line by line: by a row of its own, by one that is typed as an
  amount, or at 15% beside goods at 0%; and a discount that is larger than the goods comes off the charge too.
  One that the table leaves out of the VAT beside taxed goods, and a row that takes money off, stop
  the submission with what to do instead: **a shop whose tax template holds such a row has every sale stopped until the
  row leaves the template**. A credit note of a sale that held such a row stays as it was, and so does every invoice
  without a charge, to the byte. `output_models/charges.py` holds the rule and answers what shows such an invoice
  (zerone_print's papers, by its hook `zerone_print_declared_charges`, and this app's own two Phase 2 papers, which a
  migrate brings): the charge prints above the total before VAT where the signed XML declares it, and an invoice signed
  before this keeps its paper. Its Arabic is in zerone_translation too.
- fix(zatca): **the Phase 1 QR's VAT leaves out a delivery or service charge** (D-20261223-909, numbered by Hesham,
  registration pending): ERPNext keeps every addition to a bill in one total, which the QR stated as the VAT, so a sale
  with 11.25 of VAT and a delivery charge of 10.00 said 21.25. `tax_rows.py` tells the two apart by what a row calls
  itself, then by its rate and its account; a charge that none of these tells stays in the VAT, as it was. zerone_print
  holds the same file for the paper, so release the two together. This app's own two Phase 1 papers print that VAT above
  their QR; a migrate brings them. An invoice whose only row is on a tax account keeps its QR to the byte. A Phase 2
  invoice is not changed: its QR is the signed XML's.
- fix(zatca): **«VAT Amount» and «VAT Total Amount» of the two ZATCA integration reports leave out a delivery or service
  charge** (D-20261223-909): a sale with 11.25 of VAT and a delivery charge of 10.00 read 21.25 there. Its net and its
  total are as they were. `invoice.charges_beside_vat_by_invoice` says it of many sales in one read, for the reports of
  the other apps.

## ZerOne 0.61.21 — 2026-12-25

For ZerOne 0.5.16. No migrate step: no field, no patch.

- fix(zatca): **no ZATCA answer and no invoice XML in the logs; the downloads, the PDF, Fix Rejection and the status
  check test the invoice itself** (ZR-2707..ZR-2715, #29). The ksa log keeps the HTTP code, the size and ZATCA's codes
  and messages, never the whole answer (a clearance answer carries the cleared invoice); Error Log rows keep the size
  and SHA-256 of an XML or an answer; the CLI output is capped. `download_xml` and `download_zatca_pdf` check the
  record and the invoice (read, print), `fix_rejection` needs submit on the invoice, and
  `get_zatca_integration_status` answers an empty status for an invoice that is missing or not readable. Return values
  and signatures are unchanged.

## ZerOne 0.61.20 — 2026-12-21

For ZerOne 0.5.13. A migrate adds the cleared-copy fields on Sales Invoice Additional Fields and runs two patches:
`_2026_12_20_keep_cleared_copies` (submitted standard records that ZATCA accepted take their cleared copy from their
own logs, or are marked missing; it writes only blank records, so it can run again) and
`_2026_12_20_index_siaf_creation`.

- fix(zatca): **each line's tax from its own category, not the item's first line** (#26): the XML's totals equal the
  bill.
- fix(zatca): **a refused certificate is backed off** (#27), never «Accepted» on an unreadable answer, and each
  invoice keeps its own reason.
- feat(zatca): **ZATCA's cleared copy of a standard invoice is kept and its QR printed** (ZR-960, #28).
- feat(zatca): **the accounts users are alerted on a tax invoice not cleared an hour after issue** (z3 A, #30): holders
  of Accounts User or Accounts Manager who may read the company's invoices of that doctype; the 24-hour alert keeps
  its window and roles. Its Arabic is in zerone_translation #735.

## ZerOne 0.61.19 — 2026-12-13

For ZerOne 0.5.5. A migrate adds three fields (the signing unit on Sales Invoice Additional Fields; «default unit» and
«replaces unit» on ZATCA Business Settings) and runs two patches: `_2026_12_13_store_signing_unit` and
`_2026_12_13_mark_default_unit`. Both write only empty rows of companies with exactly one Active unit and guess
nothing. The default unit is moved only where an app declares `zatca_may_move_default_unit` (zerone_business, the
platform owner); with none declared, nobody may move it.

- feat(zatca): **one unit resolver, the signing unit stored on the invoice** (#21, K1, R-07 c). Every step (XML,
  counter, sending, Fix Rejection, PDF/A-3, the submit hooks) uses the unit stored on the invoice's record; a credit
  note uses its original's; other apps may choose one through the `zatca_unit_for_invoice` hook. With one unit and no
  hook, every step gets the same unit as before.
- feat(zatca): **a second ZATCA unit for a company without revoking the first** (#22, K2). The company's default unit,
  an explicit mark (never the oldest), takes every invoice nothing chose; a second unit needs its own unit name and
  serial. In the gap between revoking the default and making its replacement, an unchosen invoice is refused.
- fix(zatca): **the default unit moves only for the platform owner** (#23), by hand or through the cut-over tool.
- fix(zatca): **the replacement of the default unit keeps its unit name** (#24).
- fix(zatca): **opening invoices stay out of e-invoicing** (ZR-2578). An opening invoice, and a credit or debit note on
  one, gets no ZATCA record, whoever asks. ZATCA (Phase 1 or 2) is not switched on while the company has opening
  invoices in draft; the message counts them and links to them. An opening with a tax row is not submitted, ZATCA on
  or off. With ZATCA on, the refusal of an untaxed opening says to use an opening journal entry, not to add a tax row.
  An opening ZATCA already accepted keeps today's path for its notes. One whose record still waits is held: nothing
  sends it, the record is not changed, the sending list marks it, and it does not stop a certificate renewal.
  `bench --site <site> execute ksa_compliance.openings.held_records` lists them (read only). No patch.

## ZerOne 0.61.18 — 2026-12-08

For ZerOne 0.5.1 (owner D-20261208-92). Pin it only with zerone_dining 0.22.1 or later. A migrate adds the field
«Return/Debit Reason» to POS Invoice and Delivery Note.

- fix(zatca): **a credit or debit note always states its reason** (BR-KSA-17, ZR-2537). Where the company sends to
  ZATCA, a note with no «Return/Debit Reason» is refused at its submit, whichever way it is submitted; before, only
  the Desk form asked, and ZATCA rejected the note for good. POS Invoice gets the field, so its XML carries the
  cashier's reason instead of a fixed «Return of goods». A Delivery Note return gets it too, for the credit note
  ERPNext makes with «Issue Credit Note». «Fix Rejection» asks for a missing reason, so a rejected note can be sent.
  `bench --site <site> execute ksa_compliance.return_reason.notes_without_reason` lists them (read only).
  Needs zerone_dining with #174, whose dish-deposit refunds write their reason.
- fix(zatca): **the XML's payable total is what the bill charges** (ZR-2536). ERPNext's grand total is a halala off
  its own net plus VAT on some discounted bills (96.00 against 96.01); the XML states it as PayableRoundingAmount. A
  refund's rounding to whole riyals had the wrong sign and is corrected. Invoices and the ledger do not change.
- fix(zatca): **no e-invoice for a discount taken after VAT** («Is Cash or Non Trade Discount», Desk only). A bill of
  105 would have stated 115 payable. Refused at the submit and at «Fix Rejection», only where the company sends to ZATCA.

## ZerOne 0.61.17 — 2026-12-08

For the 8 Dec deploy: the tables' rows change only through their documents (ZR-2187, owner D-20261207-23).

* Every table ksa_compliance defines changes only through its document (ZR-2187): `hooks.py` lists Additional Buyer
  IDs (the Customer's `custom_additional_ids`), Additional Seller IDs (Branch, ZATCA Business Settings, the additional
  fields) and ZATCA Return Against Reference (Sales Invoice) in `zerone_rows_through_parent`, which zerone_tenant's
  fleet-wide row guard reads: a row written on its own through REST, `frappe.client.save` or a bulk delete is
  refused, for everyone; the document's own save and frappe.client's insert, delete and set_value of a row are
  unchanged. The guard that reads the list is zerone_tenant's on client sites (zerone_tenant #156) and its twin in
  zerone_platform on the control site (zerone_platform #425): until those are pinned, the list does nothing.

## ZerOne 0.61.16 — 2026-12-08

The owner's P0 for the 8 Dec deploy (D-20261208-1: «make it saudi time for saudi customers»).

- fix(zatca): **every ZATCA time is Saudi time** (`zatca_clock.py`). The XML's IssueDate/IssueTime, a prepayment
  reference's IssueDate/IssueTime and the Phase 1 QR's tag 3 are the posting moment converted from the site's zone
  (System Settings) to Asia/Riyadh. On a Riyadh site the XML does not change; on a site left on another zone the
  documents still carry the Saudi moment (BR-KSA-70: «hh:mm:ss for time expressed in AST»).
- fix(zatca): **the Phase 1 QR's time has no «Z»**: tag 3 was the moment in UTC with «Z», and ZATCA's app shows that
  clock as written, so a 02:12 Riyadh sale read 23:12 the day before. It is now Saudi time, «2026-12-08T02:12:00»,
  as the Phase 2 QR already writes it. Invoices already printed, reported or cleared are not changed.

## ZerOne 0.61.15 — 2026-12-07

For the 7 Dec backlog deploy: the POS Invoice's whole-bill discount reason (owner D-20261202-3, question 5 B), the cash
customer's simplified invoice, and the ZATCA sending controls merged after v0.61.14 (#7 and #8; their notes had been
filed under 0.61.14, which does not hold them). Existing upstream tags are preserved.

* Status list controls: `get_sending_status` takes `integration_status` (one status or a list, Resend among them),
  `attempted` (0/1, from the integration log), `min_amount` / `max_amount`, `search` (invoice number or customer;
  parameterised, LIKE wildcards escaped) and `order_by` (a whitelist: `posting_desc`, `posting_asc`, `deadline`,
  `amount_desc`, `amount_asc`), and names the `paused_companies`.
* `Pause Automatic Sending` (`sending_paused`) on ZATCA Business Settings, set with `set_sending_paused` by a ZATCA
  manager (System Manager with write on that company's settings): the hourly and scheduled jobs skip a paused
  company; a send under way finishes, and clearing on submission and «send now» go on.
* «Send all due now» (`send_all_due`): one background run of a company's due invoices past the 100 limit (up to
  1000, oldest first), under a per-company lock and the bulk job id, through send now's per-invoice checks and locked
  path; it stops when ZATCA answers Resend three times in a row (429 / 5xx).
* The «E-Invoicing Sync» page's queue button (`background_jobs.add_batch_to_background_queue`) takes POST only and a
  ZATCA manager (System Manager with write on ZATCA Business Settings); anyone else is refused and nothing is queued.
* ZerOne's required checks for zerone/main (ZR-2114): `.github/workflows/zerone.yml` with `pure` (the repo-root
  `tests/`, no bench) and `site-tests` (the package's Frappe site tests, run by ZerOne's local CI on a throwaway
  bench of the fleet image).
* ZerOne's digits check (Western digits 0-9, owner D-20261128-2): `.github/workflows/standards-digits.yml` and the
  generated standards 1.3.8 package `.zerone/standards/` it runs (zerone_erpnext #305); the scan finds nothing.
* A POS Invoice's document-level discount is reported with its reason and code, as a Sales Invoice's is (a POS Invoice
  is reported itself; its shift's consolidated invoice is not). A document-level discount with no reason set is
  reported as "Discount" (95), as an invoice line's is (BR-33).
* The discount reasons are matched by their own names whatever the language: the list was built with `_()` when the
  module was first imported, so under Arabic no stored reason matched and allowances lost their reason and code.
* A discount reason ZATCA does not list (free text, a stale or foreign name) is reported as "Discount" (95) and logged
  to the zatca log, on the document and on a line: an allowance is never sent without a reason and its code (BR-33,
  BR-CO-21; BR-42, BR-CO-23).
* ZerOne: the company's cash customer (zerone_business' `Company.zerone_cash_customer`) always gets a simplified
  (B2C) invoice, whatever the invoice mode (ZR-868).

## ZerOne 0.61.14 — 2026-12-04

ZATCA sending (#4) and its resend on a refused certificate (#10) on the 0.61.13 fork, for the 4 Dec release. Existing upstream tags are preserved.

* Standard (B2B) invoices are cleared with ZATCA on submission whatever `Sync with ZATCA` says.
* `Sync with ZATCA` gains `At a set time` (daily, at `Sending Time`) and `Every 24 hours` for simplified invoices;
  `Batches` keeps its hourly behaviour. Under the new modes the hourly job still retries failed sends and sends any
  simplified invoice 20 hours after its issue.
* «Send now» for one invoice or up to 100 (`ksa_compliance.zatca_sending.send_now` / `send_now_bulk`), a paginated
  status list (`get_sending_status`), and an alert 20 hours after issue for simplified invoices not yet reported.
* Every sender goes through one locked path, so an invoice is never sent twice at once.
* Security review fixes (ZR-873): «send now» reports `sent` only when ZATCA accepted the invoice (`outcome`: sent /
  failed / retrying, from the stored status); bulk «send now» runs as one background job per company
  (`get_bulk_send_status` for progress, one bulk job per company at a time); device-computed invoices store their
  invoice type, so standard ones clear at once and show in the type filter and the 24 hour alert; prepayment invoices
  (Payment Entry) follow the same send rule and lock and appear in the status list and «send now»; the send re-reads
  the document for update inside the lock; one failing alert no longer stops the others.
* Review fixes (r2): an `At a set time` later than the scheduler's last check of the day (after about 23:55) now
  runs at the first check after it instead of never; under the scheduled modes the 24 hour alert comes at 22 hours,
  after the 20 hour safety net has had its runs; the alert goes to users who may read that company's invoices of the
  alerted doctype (POS Invoice, Payment Entry) rather than its Sales Invoices; «send now» answers an unknown invoice
  and an unreadable one the same way, and its answer is translated; `get_sending_status` takes `near_deadline` and
  `sort` ('newest' / 'oldest'); the precomputed invoice type backfill covers sent and failed rows too; Arabic for
  every new message and field.

## ZerOne 0.61.13 — 2026-10-29

* Correct Phase 1 timestamps in the site timezone and allow address-free simplified prepayments.
* Keep additional-field generations isolated by invoice doctype and name.
* Reconcile bounded VAT rounding residues and use net-of-VAT inclusive discount bases.

This fork release includes the reviewed fixes from PR1; upstream tags are unchanged.

## 0.61.9

Contributed by [Yamen Afifi](https://github.com/yamenafifi)

* Branch Commercial Registration Number (CRN) no longer has to be unique across branches. A shared CRN now
  shows an informational warning instead of blocking the save, to support the unified national commercial
  registration (CR 2.0) in effect from April 2025. A CRN is still required for each branch when
  `Enable Branch Configuration` is on.

## 0.61.8

Contributed by [Saleh](https://github.com/HotSalsa10)

* Fix swapped Arabic exemption-reason texts for VATEX-SA-29 (Financial services) and VATEX-SA-29-7
  (Life insurance services)

## 0.61.7

Contributed by [Saleh](https://github.com/HotSalsa10)
* Fix prepayment invoice document references hard-coding the seconds component of issue-time to 00.
* Add a timeout to ZATCA API calls so a hung connection to the Fatoora gateway no longer blocks the batch sync job or
  a live-mode worker indefinitely. Timeouts surface as the existing `Resend` integration status.

## 0.61.6

* Detect and correct negative zero discount (-0.0) for invoices generated with a precision higher than two digits
* Use JavaScript (`mandatory_depends_on`) to make ZATCA payment means code field in `Mode of Payment` mandatory only in
  the form editor
  * This makes it non-mandatory to programmatic manipulation (e.g. creating it by code directly or through companies).
    This fixes errors that used to happen when creating a company or running tests.

## 0.61.5

Contributed by [abdopcnet](https://github.com/abdopcnet)
* Ignore permissions consistently when saving or submitting `Sales Invoice Additional Fields` documents.
  This doctype is not meant to be handled by users, and there were a few instances were we relied on a
  previously set flag to ignore permissions that made the code unclear
* Reload `Sales Invoice Additional Fields` in live mode if it's been modified after queuing, e.g. due to
  a hook.

## 0.61.4

* Fix migration failure due to a reference to a non-existent patch in patches.txt

## 0.61.3

* Remove `KSA Compliance Premium Announcement` popup and banners.

## 0.61.2

* Fix sales invoice custom list view settings overriding the standard listview setting causing not showing the status field value correctly in listview.

## 0.61.1

* Relax address validation for addresses outside Saudi Arabia
  * Building number does not have to be 4 digits
  * Postal code is not required, and does not have to be 5 digits
* Fix invoice transaction code for export invoices
  * The export flag is now properly set for standard invoices when any taxes and charges template has an export ZATCA
    tax category (export of goods or services)
  * An error occurs if an invoice mixes export and non-export ZATCA tax categories through item tax templates

## 0.61.0

* Add `KSA Compliance Premium` announcement in ZATCA workspace and relevant doctypes.

## 0.60.1

* Fix ZATCA desktop icon patch failure due to large size (> 1MiB). The image is now a much smaller SVG

## 0.60.0

* Add ZATCA desktop icon image.

## 0.59.0

* Add zatca desktop icon and workspace sidebar.
* Add business settings and additional fields doctypes in ZATCA workspace sidebar.

## 0.58.0

* Fix dashboard to work on v16
* Fix error looking up item-level tax templates
  * Looks like a regression from 0.50.2
* Fix print formats on v16
  * Before version 0.37.1 of ksa\_compliance, the print formats relied on item-wise tax details to retrieve tax values
    per line. While they no longer do so, the behavior is kept for when printing invoices generated on 
    ksa\_compliance versions older than 0.37.1
  * v16 has a breaking change in how item wise tax details are stored 
    ([reference](https://github.com/frappe/erpnext/wiki/Item-Wise-Tax-Details:-JSON-%E2%86%92-Child-Table)), so we
    now retrieve item wise tax details differently depending on ERPNext version
* Reduce size of QR code image in sales invoice additional fields
  * We generate the image using pyqrcode, which doesn't accept a total image size. It accepts the size for a single QR
    data module. It used to be 7, which resulted in an 847x847 image. Now it's 4, which results in 484x484

## 0.57.4

* Handle ZATCA HTTP status code 409 as a duplicate (for resend logic)
  * They used to return 208 for this, but now it's 409

## 0.57.3

* Fix Phase 1 validation when Phase 2 settings are revoked

## 0.57.2

* Enforce uppercase country code in Invoice xml

## 0.57.1

* Fix duplicate invoices entering a resend loop. We weren't properly recognizing the HTTP status code 208 returned in 
  that case.
  * Both `Sales Invoice Additional Fields` and `ZATCA Integration Log` have a new option for the integration status
    field: `Duplicate`, which we now map 208 to.
  * The HTTP status code mapping logic now maps unexpected codes in the 200-299 range to `Accepted` to avoid similar
    problems in the future if more success codes are used by ZATCA

## 0.57.0

* Use ZATCA CLI 2.10.0

## 0.56.0

* Use ZATCA CLI 2.9.0

## 0.55.4

Fix error message when fetching prepayment with tax percent zero

## 0.55.3

* Fix permission issue for `ZATCA integration status` in `Sales Invoice` and `Payment Entry` forms.

## 0.55.2

* Fix B2B customer address validation
  * If B2B customer had a linked address this address was validated against ZATCA requirements, but if B2B customer has no address linked the submission of invoice was not failing.
* Allow submitting of invoices without stamping and sending to zatca in case of revoked business settings and no re-onboarding.

## 0.55.1

* Recalculated prepayment on Sales Order to include tax in the paid amount.

## 0.55.0

* Added Support to Prepayment Invoices on Sales Order with charge type On Paid Amount

## 0.54.1

* Improved Error Messaging: Enhanced the clarity of the error message shown when a Tax Category is not selected in the Sales Taxes and Charges Template.
* Prepayment Validation: Added validation to ensure that allocated Prepayment Amounts selected in the Sales Invoice have been properly submitted to ZATCA, While skipping uncompliant prepayment invoices.
* Fix feedback destination URL formatting.

## 0.54.0

* On Creating Prepayment, This change ensures users manually calculate the tax amount, eliminating reliance on standard Payment Entry tax allocation logic. It prevents unintended tax duplication or misallocation when the prepayment is later linked to a Sales Invoice.
The prepayment tax line is now strictly enforced with the following settings:
  * Add or Deduct: Deduct
  * Considered in Paid Amount: False
  * Type: Actual
* Allow overriding feedback destination through site config to enable testing

## 0.53.0

* Use ZATCA CLI 2.8.0

## 0.52.0

* Add `is_b2b_customer` used by other apps to check whether a customer is a business customer

## 0.51.1

* Fix calculation issues related to item, tax, and discount amounts

## 0.51.0

* Update ksa compliance feedback feature:
  * Enhance the feedback functionality by integrating company details in body.
  * submit feedback through the LavaLoon system instead of sending it via email.
  * Add error handling for rate limits.
* Validate buyer address details on submitting `Standard Tax Invoice`.
* Fix error on invoice creation showing validation message
* Support all ZATCA discount reasons.
* Add `ZATCA Discount Reason` field to `Sales Invoice` and `Sales Invoice Item`.

## 0.50.3

* Fix invoice creation failure when checking for ZATCA CSID revocation

## 0.50.2

* Refactor tax handling and multi-currency support

## 0.50.1

* Fix prepayment issues

## 0.50.0

* (Internal change) Allow retrieval of revoked ZATCA Business Settings
* Add pre-payment support

## 0.49.1

* Add a feedback dialog to make it easier for users to give feedback.
    * Add new button in ZATCA Business Settings form to use the new feedback dialog.
    * Add `Feedback and Links` in zatca workspace.

## 0.48.0

* Prevent manual submission of `Sales Invoice Additional Fields` where user can submit with the intent of resending it ([Issue](https://github.com/lavaloon-eg/ksa_compliance/issues/233))
  * It should only be submitted by the hourly job or the sync page.
* Display `ZATCA Integration Status` as Intro in the `Sales Invoice`

* Add revocation option for zatca business settings and CSID.

## 0.47.0

* Support displaying `Return Against Additional References` in `ZATCA Phase 2 print format`.
* Fix letter head in ZATCA print formats.
* Add Additional IDs translation.

## 0.46.0

* Use ZATCA CLI 2.7.0

## 0.45.1

* Use ZATCA CLI 2.6.0
  * This fixes an issue with invoice ZATCA validation prior to submission
  * Refer to the [CLI release](https://github.com/lavaloon-eg/zatca-cli/releases/tag/2.6.0) for details

## 0.45.0

* Add `Return Against` in `ZATCA Phase 2 Print Format` for Debit & Credit Notes.

## 0.44.0

* Support multiple billing references for return invoices
  * Add `Return Against Additional References` custom field to sales invoice
  * The field has no ERPNext impact. The additional references are included in the XML for ZATCA
  * The field allows submitted non-return invoices for the same company/customer/supplier as the current invoice

## 0.43.2

* Fetch buyer’s postal zone from buyer details in SIAF instead of incorrectly using the seller’s postal zone.

## 0.43.1

* Consider multiple tax categories in invoice allowance amount.

## 0.43.0

* Support selecting Print Format and Language when downloading PDF/A-3b.

## 0.42.0

* Add support to generate PDF/A-3b for invoices
  * Uses ZATCA CLI 2.5.0

## 0.41.2

* Update ZATCA Phase 2 Print Format for both Sales Invoice and POS Invoice.
  * Consider missing seller and buyer other ids.
  * Consider New Feature `Enable Branch Configuration` to display branch CRN and Address.

## 0.41.1

* Add Arabic translations for multi-branch support

## 0.41.0

* Update ZATCA Business Settings and add checkbox `Enable Branch Configuration`.
* Update Branch doctype add fields for
  * Company
  * Address
  * Branch Commercial Registration Number (CRN)
* When enabling this configuration sales invoice will not be submittable without a branch specified in the sales invoice,
this requires manual configuration of an accounting dimension for branch and company.

## 0.40.1

* Fix `TaxAmount` rounding in XML if system precision > 2.

## 0.40.0

* CLI setup now grabs version 2.4.0

## 0.39.4

* Fix item line tax amount calculation if invoice is not in `SAR`.

## 0.39.3

* Use flt instead of round when calculating line amount for tax included items to ensure we use the system-configured
  rounding method
* Update "Return Reason" label in sales invoice to "Return/Debit Reason" since it's used in both cases
* Update print formats to be translatable (English/Arabic out of the box)

## 0.39.2

* Fix error messages not showing on frappe versions older than v15.17.0

## 0.39.1

* Prevent cancellation of invoices only when ZATCA phase 2 integration is enabled for the company

## 0.39.0

* CLI setup now grabs version 2.3.0

## 0.38.0

* Fix invalid tax amounts if an item is added to multiple lines
  * We now use ERPNext-computed line-level tax totals instead of item-wise tax details
  * Print formats now use line-level tax totals if present and fall back to item-wise tax details if not, to accomodate
    invoices issued prior to this change

## 0.37.2

* Fix invoice being rejected when pricing rule is applied with discount amount and margin.

## 0.37.1

* Fix various return invoice regressions in 0.37.0
  * Fix negative total and line value errors
  * Fix payable and rounding adjustment amount warnings in case of return

## 0.37.0

* Improve ZATCA validation error messages on submitting invoices (if blocking on invalid invoices is enabled)
  * We now only show errors/warnings headers if we actually have errors/warnings
  * The errors and generated XML is put into the `Error Log` to make it easier to troubleshoot instead of hunting for 
  the XML file in /tmp
* Improve XML generation to avoid excessive blank lines
* Support "Rounded Total" if enabled
  * Output rounding adjustment as is (positive or negative); previously, we used the absolute value which is wrong
  * Use the rounded total (`rounded_total`) as the payable amount instead of the grand total.
    `rounded_total = grand_total + rounding adjustment`

## 0.36.1

* Fix Return Invoice rejection when adding discount amount as amount (not percentage) on grand total

## 0.36.0

* CLI setup now grabs version 2.2.0

## 0.35.0

* Fix handling of B2B customers
  * A B2B customer has a VAT or at least one of the other IDs (TIN, CRN, etc.)
  * The compliance dialog now uses an updated filter for simplified/standard customers that respects this definition
  * When saving an invoice for a company configured to use "Standard Tax Invoices" only, we validate that the customer
    has a valid ID (VAT or other)
  * When generating XML for ZATCA, we no longer include other IDs as a `CompanyID` inside the `PartyTaxScheme` because 
    it results in validation failure

## 0.34.0

* Fix seller additional ids were returned empty in the xml if not filled.
* Include buyer additional ids in case if no vat registration number is provided for the buyer.

## 0.33.1

* Fix JRE extraction error if it was previously extracted

## 0.33.0

* Fix compliance check not showing the error message if an exception occurs
  * This happens for missing configurations, e.g. not having a sales taxes and charges template set for the company
* Migrate ZATCA files under the site directory to avoid loss upon update on frappe cloud
  * Certificates, keys, and CSRs are now stored in `{site}/zatca-files`
  * Tools (CLI and JRE) are now stored in `{site}/zatca-tools`
  * A patch migrates existing files if any, but it'll only work for self-hosted instances (on frappe cloud, the files
    would be lost before the patch is run)

## 0.32.2

* Fix print format company filter for POS Invoice Phase 2
* Fix return POS invoices getting rejected due to missing reason
  * Use hard-coded return reason "Return of goods"

## 0.32.1

* Fix invoice rejection when user increases the item rate on sales invoice.

## 0.32.0

* Delete obsolete print formats
* Add phase 2 support for POS Invoice
  * `Sales Invoice Additional Fields` and `ZATCA Integration Log` can now link to `POS Invoice`
  * `Sales Invoice Additional Fields` are now created for POS invoices and skipped for consolidated sales invoice 
    (created from POS invoices when closing the POS)
  * Added phase 2 print format for POS Invoice that includes the QR from the corresponding additional fields doc

## 0.31.0

* Support invoice discount on `Grand Total`.

## 0.30.3

* Enhance Fatoora Server Url patch to remove spaces for each company fatoora server url.

## 0.30.2

* Fix `ZATCA Integration Log` to store the actual raw response returned by ZATCA instead of a JSON serialization of
  a parsed response. This ensures we can catch bugs in our parsing logic, as well as unexpected changes in the ZATCA
  response format
* Use `clearanceStatus` from ZATCA responses as `ZATCA Integration Log` status instead of `status`. This fixes
  blank status for cleared invoices

## 0.30.1

* Use ZATCA CLI 2.1.1 which includes updated schematrons for validation

## 0.30.0

* Add ZATCA Integration Summary and ZATCA Integration details reports.
* Add Checkbox for automatic configuration for VAT accounts in `ZATCA Business Settings`
* Fix automatic creation of Tax account on creating new `ZATCA Business Settings` when System Language is not English.

## 0.29.1

* Hot Fix for print format displaying last ZATCA Business Settings info. instead of current company settings.

## 0.29.0

* Support blocking sales invoice submission on ZATCA validation failure
  * Add a new setting `Block Invoice on Invalid XML` to `ZATCA Business Settings`
  * CLI setup now grabs version 2.1.0 (required for blocking support)
  * Upon sales invoice submission, we now throw an exception and show errors/warnings from ZATCA validation if any

## 0.28.0

* Support multiple tax categories in sales invoice.
* Add new ZATCA Tax Category
  * Code: VATEX-SA-DUTYFREE,
  * Reason: Qualified Supply of Goods in Duty Free area

## 0.27.0

* Add a new tab in ZATCA Phase 2 Business Settings for configuration of the tax account per company.
* Create Tax Category, Sales Taxes and Charges template and Item tax template and link them to the tax account created on creating new ZATCA Business Settings
* Set ZATCA Business Settings Fields to Be readonly only after onboarding except for system manager.
  * Updated fields: Company, Unit Name, Unit Serial, Address, seller name, VAT Registration Number and additional ids.

## 0.26.0

* Remove `Fatoora Server Url` field and replace it with `Fatoora Server` Select Field with 3 options `['Sandbox', 'Simulation', 'Production']`
* Automatic update of the new `Fatoora server` field with the server that was already in the `Fatoora Server Url` field. 

## 0.25.1

* Merge hot fixes from master (from 0.23.2)

## 0.25.0

* Support item tax included in basic rate.

## 0.24.2

* Hot fix for customer creation on frappe v15.38.0 ([Issue](https://github.com/lavaloon-eg/ksa_compliance/issues/86))
* Fix showing done only without displaying error message on Perform Compliance Check when there is an issue in company setup.

## 0.24.1

* Fix not showing additional buyer ids for customer when creating a new customer using quick entry.

## 0.24.0

* Support item discounts

## 0.23.3

* Hot Fix for print format displaying last ZATCA Business Settings info. instead of current company settings.

## 0.23.2

* Hot fix: Use seller name instead of company name when generating CSR. Seller name is meant to be the company name
  in communications with ZATCA, and can be edited directly (whereas company name is internal)
* Hot fix: When parsing ZATCA errors, handle plain string errors without code or category. In certain cases, like the 
  seller name being too long, the ZATCA response included plain errors which caused error parsing itself to fail prior
  to logging the failure

## 0.23.1

* Hot fix for customer creation on frappe v15.38.0 ([Issue](https://github.com/lavaloon-eg/ksa_compliance/issues/86))

## 0.23.0

* Support submitting sales invoice with different currencies as per ZATCA acceptance criteria.
* Show print format of POS, Phase 1 and Phase 2 in current invoice currency.

## 0.22.1

* Include ZATCA Validation on sales taxes and charges table only if company has active phase 1 or phase 2 business settings

## 0.22.0

* Add ZATCA phase 1 print format for `POS Invoice`

## 0.21.1

* Fix compliance errors when specifying "simplified" or "standard" explicitly

## 0.21.0

* Track which `Sales Invoice Additional Fields` is latest in case of multiple submissions for the same invoice  due to
  rejection
* Limit fixing rejection to the latest sales invoice additional fields document
* Fix dashboard rejected invoice count
  * If an invoice receives multiple rejections, it counts as one rejected invoice now.

## 0.20.2

* Validate that sales invoice has tax rate in Sales Taxes and Charges Table in Phase 1 and Phase 2.
* Show all validation errors in one message on saving sales invoice.

## 0.20.1

* Fix parsing of ZATCA API responses
  * This should result in displaying actual error messages instead of just reporting the HTTP exception
* Fix simulation environment compliance CSID request
  * Requires ZATCA CLI version >= 2.0.1

## 0.20.0

* Update ZATCA workspace
  * Add link to overall integration dashboard
  * Add link to phase 1 business settings
  * Add link to tax categories
* Use `item_code` instead of `item_name` when accessing item tax details in print format of phase 1 and phase 2
* Fix a bug in phase 1 print format where the company address is displayed for the buyer instead of the buyer address in case 
  of Standard Tax Invoice
* Fix calculation of sum of allowance on invoice to be (invoice discount amount) + (sum discount amount on item)
* Validate that sales invoice has tax rate in Sales Taxes and Charges Table in case of enabled ZATCA Phase 2 integration

## 0.19.0

* Update compliance to handle both simplified and standard checks based on the configured type of transactions
  * If it's "Let the system decide", we prompt the user for simplified and standard customers and perform compliance
    for both
* Do not require a tax category if the sales invoice company does not have an enabled ZATCA phase 2 integration (`ZATCA
  Business Settings` with `Enable ZATCA Integration` checked)

## 0.18.0

* Support arabic translation for ZATCA tax categories.
* Add link for related integration log in Sales Invoice Additional Fields.
* Fix buyer country code in ZATCA XML
  * We used to include the country ID itself (e.g. Saudi Arabia) instead of the code (SA)
* Fix detection of standard sales invoices when ZATCA business settings is set to "Let the system decide"
  * We rely on whether the buyer has a VAT registration number, but we were setting buyer info after we've already
    detected invoice type, resulting in always thinking it's a simplified invoice.
* Specify invoice types when generating CSR
  * We used to hard code 0100 (simplified). Now we generate 1000 (standard), 0100 (simplified), or 1100 (both) depending
    on the configuration in ZATCA business settings
  * Note that this requires redoing the onboarding (production only) if the setting is changed because it requires 
    doing compliance checks for that invoice type.
* Update clearance API integration to send the "Clearance-Status" flag
* Fix company ID in buyer details (XML)
* Use due date as delivery date for standard invoices
* Rely on standard calculations of item tax details in print format.
  * Remove custom tax total and custom total after tax from sales invoice items.
* Remove custom qr code field in sales invoice

## 0.17.0

* Fix errors from non-escaped content in simplified invoice XML: Customer name, item name, etc.
* Fix and revamp simplified invoice compliance checks
  * Move compliance checks to the background queue to avoid timeouts
  * Add progress reporting
  * Tax category is now required for the compliance check since we've added a validation for it on invoice validate
  * Require all fields in the compliance prompt
  * Report the detailed ZATCA responses in an error log and link to it after the operation to enable users to report 
    problems

## 0.16.0

* Default to "Standard rate" if a sales invoice doesn't specify a tax category
  * We added a validation check to ensure a tax category is present, but that doesn't work for old submitted invoices.
    Such invoices could have been rejected for a variety of reasons, and we need to default to S tax category if they
    don't specify one when attempting to fix the rejection.
* Support fixing rejected sales invoices 
  * A fixable rejection can happen in mainly two cases:
    1) Bad or missing ZATCA configuration that leads to rejection. These cases can be fixed by updating the 
       configuration and generating another 'Sales Invoice Additional Fields' document for the invoice to submit to
       ZATCA
    2) An application bug that results in generating an invalid XML. These cases can be fixed by updating the app to a 
       later version that fixes the issue, then generating another 'Sales Invoice Additional Fields' document to submit
       to ZATCA
  * This change adds a custom button to the 'Sales Invoice Additional Fields' document that allows users to trigger the
    aforementioned generation.
  * Also, the invoice counter was appended to the 'Sales Invoice Additional Fields' name expression to ensure uniqueness.

## 0.15.0

* Add invoice line tax category and taxable amount in ZATCA XML
* Filter addresses in ZATCA phase 1 settings based on company

## 0.14.0

* Add QR code as a scannable image in Sales Invoice Additional Fields.
* Add ZATCA tax category exemption reason and code if applicable
* Remove negative values in print format on credit note issue

## 0.13.0

* Add automatic ZATCA CLI setup
  * There's now a new "CLI" tab in "ZATCA Business Settings"
  * In "Automatic" mode, we download the JRE and CLI automatically and fill in the CLI path and Java home path
  * In "Manual" mode, CLI path is specified by the user. Java home path is optional
  * Existing "ZATCA Business Settings" are automatically set to "Manual" by a patch upon deploying this change
  * New "ZATCA Business Settings" default to "Automatic"

## 0.12.1

* Use ZATCA phase 1 settings in phase 1 print format
* Fix tax calculation for tax templates with tax included in basic rate.

## 0.12.0

* Add ZATCA Phase 1 Print Format.
* Prevent Cancellation of Sales Invoice and Sales Invoice Additional Fields.
* Prevent Deletion of a Configured ZATCA Business Settings, ZATCA EGS, ZATCA Invoice Counting & ZATCA Precomputed Invoice.

## 0.11.0

* Add ZATCA workspace and dashboard
* Remove spurious ZATCA error logs (useless results/validation errors)
* Rework submission to ZATCA to avoid committing partial invoices

This rework addresses a problem in live sync mode, where we immediately submit
invoices to ZATCA upon invoice submission.

Here's how it worked before this change. When an invoice is submitted
(`on_submit` hook), we create an associated 'Sales Invoice Additional Fields'
document (SIAF for short) which produces the signed XML that'll be sent to
ZATCA. If live sync is enabled, we immediately committed at this point
before submitting the SIAF, which submits it to ZATCA in the `before_submit`
method. The db commit was added as part of handling the 'Resend' scenario in
ZATCA where there's an internal ZATCA error requiring us to resend the XML as
is later. In that case, we wanted to keep the SIAF as draft, which we did by
raising an exception in `before_submit`. The database commit was added to
preserve the SIAF, as frappe rolls back the transaction when an exception is
raised.

During frappe's review, they pointed out that committing during the `on_submit`
hook is problematic, since it may involve other apps with hooks that haven't
been called yet. These apps may raise an error that requires rolling back the
invoice submission transaction, only that won't work because we've already
committed.

The old logic has several issues:
* It makes submitting the document submit to ZATCA. Aborting a document
submission requires raising an exception, which gave us no choice other than to
make the problematic commit or switch some tables to MyISAM or Aria
non-transactional engines. If we reverse the notion--i.e. we submit to ZATCA,
and only if that results in a non-Resend status, we submit the document--we
no longer have to raise an exception to abort anything. Submission only happens
when everything's fine, and no custom logic is needed in `before_submit`.
* It runs too much logic in the context of invoice submission. Initially, we
thought it would be a good idea to abort invoice submission completely if it
failed ZATCA integration. However, as the ZATCA integration got more complicated
(e.g. resend), this behavior no longer makes sense. If an ERPNext invoice is
submitted successfully, it should go through. If ZATCA integration fails later
(e.g. due to a misconfiguration), the invoice can be corrected after
fixing the configuration with debit/credit notes.

The new behavior is as follows:

Upon invoice submission, we insert the SIAF as "Ready for Batch". If live sync
is enabled, we queue the submission to ZATCA `submit_to_zatca` after commit
(`enqueue_after_commit=True`). If the transaction rolls back, we're fine because
the ZATCA submission won't run. If the invoice submission commits, our ZATCA
submission logic doesn't run in the context of a document submission, so it
doesn't raise any exceptions. It chugs along, creating logs, updating itself
with the result received from ZATCA. If the integration status is anything
other than 'Resend', it submits itself.

As part of this new behavior, we're removing the permission to "Submit" SIAF
from Desk from users. We'll likely add a new action on the SIAF to submit to
ZATCA at some point. For now, such cases are covered by running the sync process
manually from the 'EInvoicing Sync' page.

## 0.10.1

* Fix jinja error if taxes are not defined for any lines in the invoice
    * Previously, our tax logic only added the relevant fields if tax details were found in the item wise tax details on
      taxes and charges template for the invoice. That meant if this info was missing for any reason, our template would
      raise an excpetion when trying to round the non-existent "total_amount" for the item line
    * We now properly set the tax percent and tax amount to 0 if they're missing
    * This will generate a proper invoice which will later fail ZATCA validation (e.g. during compliance)

## 0.10.0

* Create ZATCA phase 1 business settings.
* Add phase 1 QR code generator jinja function: `get_zatca_phase_1_qr_for_invoice`, which accepts a single
  parameter: `invoice_name`
* Fix `Sales Invoice Additional Fields` not created for standard tax invoices
* Update item tax calculation to use sales taxes and charges if item has no item tax template.
* Rename KSA Simplfied print format to ZATCA Phase 2 Print Format.

## 0.9.0

* Fix tax calculation to consider items quantities.
* Remove references to 'Lava' from the app (mainly lava-cli to zatca-cli)

## 0.8.0

* Add Qr Image to sales invoice additional fields, to be used in print format.
* Create print format for all types of invoices
* Add Purchase Order Reference to Zatca generated XML file.

## 0.7.0

* Ignore permissions when inserting ZATCA integration log
* Fix item total amount in sales invoice additional fields for return invoices
* Abort submission for sales invoice additional field document if the status is resend.
* Update ZATCA integration log with Zatca status.
* Autoname method for ZATCA integration log.
* Add Last Attempt field in additional field doctype.
* Update incorrect sales invoice additional fields.
    * Set blank integration status to Resend.
    * Draft the updated documents to resend them again.
* Update NULL last attempt in sales invoice additional fields set equal to modified.
* Fix invoice submission error when lava_custom is not installed

## 0.6.0

* Add support for precomputed invoices from POS devices
* Make precomputed invoice and sales invoice additional fields UUID unique to safeguard against bugs causing double
  ZATCA submissions

## 0.5.0

* Update e-invoice sync patch
    * Change timeout to 58 minutes so that we can run it hourly
    * Run it hourly
    * Sort additional fields by creation (oldest first)
    * Run in batches (of 100 by default)
    * Add more logging

## 0.4.0

* Ignore permissions when creating sales invoice additional fields
* Skip additional fields for invoices issued before 2024-03-01
* Add a flag to control ZATCA XML validation and make it disabled by default
* Switch signed invoice XML from an attachment to a field for performance reasons

## 0.3.0

* Submit Sales invoice additional field directly only if the sync mode is live.
* Initialize e_invoicing_sync page to run the batch mode.
* Fix error when storing ZATCA API result
* Update invoice counter/hash logic to use locking to guarantee serialization
* Fix buyer details street name being included in the XML if not defined (used to insert an error as the street name)
* Fix payable amount in XML to be set using grand total.
* Adding Tax Total with Subtotal in XML To handle sending tax currency code.
* Adding integration status field in sales invoice additional fields depends on response status code.
* Set invoice hash in sales invoice additional fields read only.
* E Invoicing Sync page to be shown in search bar.
* Fix taxable amount and Line price amount in XML to be net amount.
* Fix Credit note invoice submission issue.
* Skip additional fields if ZATCA settings are missing or setup is incomplete
* Add mode of payment "payment means code" custom field
* Use payment means code when generating XML to pass credit note validation
* Add support for compliance checks

## 0.2.0

* Use a hard-coded private key if the configured URL is for the sandbox environment
* Do not use ':' in XML filenames (from timestamp)
* Various fixes to simplified invoice format to pass validation
* Add invoice validation; messages/errors show up on a validation tab on the Sales Invoice Additional Fields doctype
* Improve API response handling

## 0.1.3

* Make the temp prefix is random

## 0.1.2

* Use a temporary prefix with temp file names to avoid clashes

## 0.1.1

* Fix certificate extraction from production CSID
* Fix previous invoice hash

## 0.1.0

* XML Templates:
    * Create Tax invoice template.
    * Create Simplified tax invoice template.
    * Add a method to generate XML regarding invoice type.
* Create E-Invoicing-Sync page to run the sync batch.
    * Initiate the batch flow to Sync E-invoices Individually.
* ZATCA Business Settings
    * Onboarding: Compliance and production CSID support
    * Signing and QR generation
    * Invoice reporting and clearance support, although it currently fails with bad request
