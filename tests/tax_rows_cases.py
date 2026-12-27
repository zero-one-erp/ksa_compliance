"""The taxes tables of real sales, and what of each is not its VAT.

One table for the two apps that hold the rule (tax_rows.py): the QR code (ksa_compliance) and the paper it is printed on
(zerone_print). Like the rule, this file is the same to the byte in both.
"""

#: The accounts: (account type, root type), as ERPNext's chart keeps them.
ACCOUNTS = {
    'VAT 15% - C': ('Tax', 'Liability'),
    'VAT 0% - C': ('Tax', 'Liability'),
    'المخرجات - C': ('Tax', 'Liability'),
    'المخرجات 0 - C': ('Tax', 'Liability'),
    'البلدية - C': ('Tax', 'Liability'),
    'التبغ - C': ('Tax', 'Liability'),
    'Output - C': ('', 'Liability'),
    'ضريبة القيمة المضافة - C': ('', 'Liability'),
    'Courier dues - C': ('', 'Liability'),
    'Dues - C': ('', 'Liability'),
    'Retention - C': ('', 'Asset'),
    'Prepaid - C': ('', 'Asset'),
    'Service dues - C': ('Chargeable', 'Liability'),
    'Delivery - C': ('Income Account', 'Income'),
    'Service - C': ('Income Account', 'Income'),
    'Freight - C': ('Chargeable', 'Expense'),
    'Other costs - C': ('', 'Expense'),
    'Sales - C': ('Income Account', 'Income'),
    'Duties - C': ('Tax', 'Expense'),
}


def row(description, account, amount, rate=None, **over):
    """A tax row as ERPNext keeps it: at a rate, or of an amount alone where it has none."""
    return {
        'description': description,
        'account_head': account,
        'charge_type': 'Actual' if rate is None else 'On Net Total',
        'rate': rate or 0,
        'tax_amount': amount,
        'tax_amount_after_discount_amount': amount,
        **over,
    }


# The VAT, as a shop may keep it: at its rate, at the rates of its items' own templates, or an amount as a web shop's order
# brings it. It says VAT, or «ضريبة», or nothing
VAT = row('KSA VAT 15%', 'VAT 15% - C', 11.25, 15)
VAT_BY_ITEMS = row('VAT 15%', 'المخرجات - C', 11.25, 0)
VAT_AMOUNT = row('ضريبة القيمة المضافة', 'المخرجات - C', 11.25)
VAT_5 = row('VAT 5%', 'المخرجات - C', 3.75, 5)
VAT_ZERO = row('VAT 0%', 'VAT 0% - C', 0.0, 0)
TAX = row('ضريبة 15%', 'المخرجات - C', 11.25, 15)
TAX_BY_ITEMS = row('ضريبة الأصناف', 'المخرجات - C', 11.25, 0)
TAX_AMOUNT = row('ضريبة', 'المخرجات - C', 11.25)
TAX_5 = row('ضريبة 5%', 'المخرجات - C', 3.75, 5)
TAX_ZERO = row('ضريبة صفرية', 'المخرجات 0 - C', 0.0, 0)
NO_NAME = row('Output', 'المخرجات - C', 11.25, 15)
NO_NAME_BY_ITEMS = row('Output', 'المخرجات - C', 11.25, 0)
NO_NAME_AMOUNT = row('Output', 'المخرجات - C', 11.25)
# The charges: by their name, and what they say of the tax
DELIVERY = row('رسوم توصيل', 'Delivery - C', 10.0)
DELIVERY_WITH_VAT = row('رسوم توصيل شاملة ضريبة القيمة المضافة', 'Delivery - C', 10.0)
COURIER = row('Private courier', 'Courier dues - C', 10.0)
COURIER_WITH_TAX = row('رسوم شحن شاملة الضريبة', 'Courier dues - C', 10.0)
OUTSIDE_VAT = row('رسوم حكومية غير خاضعة لضريبة القيمة المضافة', 'Courier dues - C', 10.0)
UNDER_TAX = row('رسوم توصيل خاضعة للضريبة', 'Courier dues - C', 10.0)
SERVICE = row('رسوم خدمة 10%', 'Service - C', 7.5, 10)
SERVICE_BEFORE_VAT = row('رسوم خدمة 10% قبل ضريبة القيمة المضافة', 'Service dues - C', 7.5, 10)
# At the VAT's own rate, of the 60.00 served at a table
SERVICE_15 = row('رسوم خدمة 15%', 'Service dues - C', 9.0, 15)
SERVICE_15_BEFORE_TAX = row('رسوم خدمة 15% قبل الضريبة', 'Service dues - C', 9.0, 15)
SERVICE_15_BEFORE_VAT = row('رسوم خدمة 15% قبل ضريبة القيمة المضافة', 'Service dues - C', 9.0, 15)
SERVICE_15_AND_TAX = row('رسوم خدمة 15%، الضريبة مشمولة', 'Service dues - C', 9.0, 15)
SERVICE_TAX_15 = row('ضريبة خدمة 15%', 'Service dues - C', 9.0, 15)
# The VAT on a delivery of 10.00
DELIVERY_TAX = row('ضريبة الشحن', 'Duties - C', 1.5)
RETENTION_BEFORE_VAT = row('محتجز 10% قبل ضريبة القيمة المضافة', 'Retention - C', -7.5, -10)
TOBACCO = row('رسوم التبغ', 'التبغ - C', 10.0)
TOBACCO_BY_ITEMS = row('ضريبة التبغ', 'التبغ - C', 20.0, 0)
EXCISE = row('الضريبة الانتقائية', 'التبغ - C', 10.0)
MUNICIPAL = row('ضريبة البلدية 5%', 'البلدية - C', 3.75, 5)
# Charges with a name that the rule does not know: their account and their rate tell them, where these can
COVER = row('Cover', 'Dues - C', 10.0)
COVER_15 = row('Cover 15%', 'Dues - C', 9.0, 15)
CITY_TAX = row('City tax', 'Dues - C', 10.0)
PACKING_WITH_TAX = row('تغليف شامل الضريبة', 'Duties - C', 10.0)


def on(account, tax):
    return {**tax, 'account_head': account}


#: (the sale, its rows, what they add up to beside the VAT)
CASES = [
    ('VAT alone', [VAT], 0),
    ('no row at all', [], 0),
    ('a delivery', [VAT, DELIVERY], 10),
    (
        'a delivery that is itself taxed',
        [DELIVERY, row('VAT 15%', 'VAT 15% - C', 12.75, 15, charge_type='On Previous Row Total')],
        10,
    ),
    ('two charges', [VAT, DELIVERY, row('Freight', 'Freight - C', 2.5)], 12.5),
    ('a delivery at 0%, and one that is paid', [VAT, row('رسوم توصيل 0%', 'Delivery - C', 0.0, 0), DELIVERY], 10),
    ('a retention', [VAT, row('Retention 10%', 'Retention - C', -7.5, -10)], -7.5),
    ('a tax withheld', [VAT, row('ضريبة الاستقطاع', 'المخرجات 0 - C', -3.75)], -3.75),
    ('VAT that the shop pays itself', [VAT, row('تحمل ضريبة القيمة المضافة', 'Other costs - C', -11.25)], -11.25),
    ('and at its rate', [VAT, row('تحمل ضريبة القيمة المضافة', 'Dues - C', -11.25, -15)], -11.25),
    (
        "the VAT on the delivery's total",
        [row('ضريبة 15%', 'Output - C', 12.75, 15, charge_type='On Previous Row Total'), on('Duties - C', COVER_15)],
        9,
    ),
    ('a tax at another rate', [VAT, row('ضريبة السياحة 10%', 'Dues - C', 7.5, 10)], 7.5),
    ('the tax in force', [row('الضريبة المعمول بها 15%', 'Output - C', 11.25, 15), on('Duties - C', CITY_TAX)], 10),
    ('VAT that is kept as an asset', [on('Prepaid - C', VAT_AMOUNT), on('Duties - C', CITY_TAX)], 10),
    ('a fee by rate', [VAT_AMOUNT, row('رسوم بلدية 2.5%', 'Courier dues - C', 1.88, 2.5)], 1.88),
    # What reads as a rate and is none
    ('a fee of 15.00 a piece', [on('Output - C', NO_NAME), {**COVER_15, 'charge_type': 'On Item Quantity'}], 9),
    ('an amount that kept a rate', [on('Output - C', NO_NAME), {**COVER_15, 'charge_type': 'Actual'}], 9),
    # No VAT to pay
    ('a delivery and no row for the VAT', [DELIVERY], 10),
    ("a fee on the courier's account and no row for the VAT", [on('Courier dues - C', DELIVERY)], 10),
    ('a tax of its own and no row for the VAT', [on('Courier dues - C', MUNICIPAL), COURIER], 13.75),
    ('a service charge and no row for the VAT', [SERVICE], 7.5),
    ("a service charge by the items' own templates", [row('رسوم خدمة', 'Dues - C', 10.0, 0)], 10),
    ('a retention and no row for the VAT', [row('ضمان 10%', 'Dues - C', -7.5, -10)], -7.5),
    ('goods that are exempt by name', [row('مبيعات معفاة من الضريبة', 'Output - C', 0.0, 0), COVER], 10),
    ('goods that are exempt from VAT by name', [row('Sales exempt from VAT', 'Output - C', 0.0, 0), COVER], 10),
    (
        'a delivery at 0% that speaks of the tax',
        [row('توصيل معفى من الضريبة', 'Courier dues - C', 0.0, 0), on('Courier dues - C', DELIVERY)],
        10,
    ),
    ('and beside VAT with no name', [NO_NAME_AMOUNT, row('توصيل معفى من الضريبة', 'Courier dues - C', 0.0, 0)], 0),
    # Told by its account's name, whatever the description says
    ('VAT by its account alone', [row('مخرجات 15%', 'ضريبة القيمة المضافة - C', 11.25), VAT_ZERO], 0),
    (
        'and beside words that speak of the tax',
        [row('مبيعات شاملة الضريبة', 'ضريبة القيمة المضافة - C', 11.25), VAT_ZERO],
        0,
    ),
    ('VAT on two lines', [row('القيمة\nالمضافة', 'Output - C', 11.25), VAT_ZERO], 0),
    # A row on the VAT's own account is VAT, unless its name and its rate tell a charge: a shop may keep its fees there too
    ('VAT on the goods and on the rest', [on('Output - C', TAX), row('On the rest', 'Output - C', 1.5)], 0),
    ('VAT on the goods and on the delivery', [on('Output - C', TAX), on('Output - C', DELIVERY_TAX)], 0),
    ('VAT that is taken back', [TAX, row('إلغاء ضريبة القيمة المضافة', 'المخرجات - C', -11.25, -15)], 0),
    ('and that says tax alone', [TAX, row('إلغاء الضريبة', 'المخرجات - C', -11.25, -15)], 0),
    ("a retention on the VAT's own account", [TAX, on('المخرجات - C', RETENTION_BEFORE_VAT)], -7.5),
    ("a delivery on the VAT's own account", [TAX, on('المخرجات - C', DELIVERY)], 10),
    (
        "a tobacco fee on the VAT's own account",
        [on('Output - C', VAT_BY_ITEMS), on('Output - C', TOBACCO_BY_ITEMS)],
        20,
    ),
    # The account's name is the VAT's there, not the fee's
    ('a delivery on an account that is called VAT', [VAT, on('VAT 15% - C', DELIVERY)], 10),
    ('and that speaks of VAT itself', [VAT, on('VAT 15% - C', DELIVERY_WITH_VAT)], 10),
    ('a retention there', [VAT, on('VAT 15% - C', RETENTION_BEFORE_VAT)], -7.5),
    ('a delivery on the account of the 0% row', [VAT_ZERO, on('VAT 0% - C', DELIVERY)], 10),
    ('one that goes outside the city', [VAT_ZERO, row('توصيل خارج الرياض', 'VAT 0% - C', 10.0)], 10),
    ('one that says it includes VAT', [VAT_ZERO, on('VAT 0% - C', DELIVERY_WITH_VAT)], 10),
    (
        'a delivery that includes the tax, beside sales that are subject to it',
        [row('مبيعات خاضعة للضريبة', 'VAT 15% - C', 11.25), on('VAT 15% - C', COURIER_WITH_TAX)],
        10,
    ),
    # On an account that is called VAT, what is subject to the tax is a charge only beside a surer row, such as one that its
    # rate tells. Else it may be the VAT on what it names
    ('a delivery that is subject to the tax', [on('VAT 15% - C', NO_NAME), on('VAT 15% - C', UNDER_TAX)], 10),
    (
        'services subject to the tax, and exempt goods, on one account',
        [row('خدمات خاضعة للضريبة', 'VAT 15% - C', 11.25), on('VAT 15% - C', VAT_ZERO)],
        0,
    ),
    (
        'goods and services that are subject to it, on one account',
        [
            row('مبيعات خاضعة للضريبة', 'VAT 15% - C', 7.5),
            row('خدمات فيلا خاضعة للضريبة', 'VAT 15% - C', 1.5),
            row('خدمات لاحقة تخضع للضريبة', 'VAT 15% - C', 0.75),
            row('Service no. 5, subject to tax', 'VAT 15% - C', 1.0),
            row('خدمات ما بعد البيع\nالخاضعة للضريبة', 'VAT 15% - C', 0.5),
        ],
        0,
    ),
    # Where no row there has a better name, the account's name tells them all
    ('VAT that is called a fee', [row('رسوم حكومية', 'VAT 15% - C', 11.25), VAT_ZERO], 0),
    (
        'and for two groups of goods',
        [row('رسوم حكومية', 'VAT 15% - C', 7.5), row('رسوم حكومية', 'VAT 15% - C', 3.75), VAT_ZERO],
        0,
    ),
    # An income or expense account is not the VAT's own, nor is that of a 0% row beside a surer one
    ('VAT and freight on one expense account', [on('Other costs - C', VAT), on('Other costs - C', COVER)], 10),
    ('a fee on the account of the 0% row', [VAT, TAX_ZERO, on('المخرجات 0 - C', COVER)], 10),
    ('two rows with no account yet', [on(None, VAT), on(None, COVER)], 10),
    # A discount: what is left of a charge counts, also where nothing is
    (
        'a delivery after a discount',
        [VAT, row('رسوم توصيل', 'Delivery - C', 10.0, tax_amount_after_discount_amount=9.0)],
        9,
    ),
    (
        'a delivery that a discount took whole',
        [VAT, row('رسوم توصيل', 'Delivery - C', 10.0, tax_amount_after_discount_amount=0.0)],
        0,
    ),
    (
        'a delivery saved before ERPNext kept what is left',
        [VAT, row('رسوم توصيل', 'Delivery - C', 10.0, tax_amount_after_discount_amount=None)],
        10,
    ),
    # Nothing says what these are, and nothing on the sale is VAT more surely: they stay in it, as they were
    ('an amount with no name', [on('Output - C', NO_NAME_AMOUNT)], 0),
    ('beside a charge at 0%', [NO_NAME_AMOUNT, row('Cover 0%', 'Dues - C', 0.0, 0)], 0),
    ('15% with no name, on an income account', [on('Sales - C', NO_NAME)], 0),
    ("the items' rates with no name, on an income account", [on('Sales - C', NO_NAME_BY_ITEMS)], 0),
    ('«رسوم 15%»', [row('رسوم 15%', 'Output - C', 11.25, 15)], 0),
    ('what the services put out, on a tax account', [row('مخرجات الخدمات', 'المخرجات - C', 11.25)], 0),
    ("and at the items' rates, beside a fee", [row('Output services', 'المخرجات - C', 11.25, 0), DELIVERY], 10),
    ('but not an amount on an income account', [on('Sales - C', COVER)], 10),
    # Of two amounts with no name of their own, on two tax accounts or on two other liabilities, the one that speaks of the
    # tax is surer. On a tax account it is surer than a 0% row too
    (
        'sales subject to VAT, and exempt ones',
        [row('المبيعات الخاضعة لضريبة القيمة المضافة', 'المخرجات - C', 11.25), VAT_ZERO],
        0,
    ),
    (
        'sales subject to the tax, and a service charge',
        [row('المبيعات الخاضعة للضريبة', 'Output - C', 11.25), SERVICE_15],
        9,
    ),
    ('sales subject to the tax, and packing', [row('المبيعات الخاضعة للضريبة', 'المخرجات - C', 11.25), COVER], 10),
    ('exempt goods, and packing that speaks of the tax', [VAT_ZERO, on('Dues - C', PACKING_WITH_TAX)], 10),
    ('packing that speaks of the tax, on an income account', [on('Sales - C', PACKING_WITH_TAX)], 10),
    (
        'sales subject to the tax, and a fee on the account of the exempt ones',
        [row('المبيعات الخاضعة للضريبة', 'المخرجات - C', 11.25), TAX_ZERO, on('المخرجات 0 - C', COVER)],
        10,
    ),
    ('packing by rate that speaks of it', [VAT_ZERO, row('تغليف 10% شامل الضريبة', 'Duties - C', 7.5, 10)], 7.5),
    # What names a charge and a tax may be either: VAT, unless a row is surer. At another rate it is a charge like any
    # other. Where a shop keeps its charges, a 0% row is surer
    ('a tax on the goods and one on the delivery', [TAX_AMOUNT, DELIVERY_TAX], 0),
    ('the same on two other liabilities', [on('Output - C', TAX_AMOUNT), on('Dues - C', DELIVERY_TAX)], 0),
    ('a tax on the delivery, and exempt goods', [on('Output - C', DELIVERY_TAX), VAT_ZERO], 0),
    (
        'exempt goods, and a delivery that says a tax',
        [VAT_ZERO, row('Delivery, tax included', 'Delivery - C', 10.0)],
        10,
    ),
    ('exempt goods, and a service tax at 10%', [VAT_ZERO, row('ضريبة خدمة 10%', 'Service dues - C', 7.5, 10)], 7.5),
    ('a tax on the services at 0%', [on('Sales - C', VAT), row('ضريبة الخدمات 0%', 'المخرجات 0 - C', 0.0, 0)], 0),
    # And the least of them is surer than a charge on a tax account
    ('an amount with no name, and a tobacco fee', [on('Output - C', NO_NAME_AMOUNT), TOBACCO], 10),
    ('15% with no name on an income account, and a tobacco fee', [on('Sales - C', NO_NAME), TOBACCO], 10),
    ('a tax on the delivery there, and a tobacco fee', [on('Sales - C', DELIVERY_TAX), TOBACCO], 10),
    ("the items' rates there, and a tobacco fee", [on('Sales - C', NO_NAME_BY_ITEMS), TOBACCO], 10),
]


def title(tax):
    how = 'an amount' if tax['charge_type'] == 'Actual' else f'at {tax["rate"]:g}%'
    return f'{tax["description"]} ({how}, {tax["account_head"]})'


#: Every way to keep the VAT, on an account typed Tax, on another liability and on an expense account, beside every charge.
#: With no name it is not told on an expense account: a charge is as likely there
WAYS = [
    on(account, vat)
    for vat in (VAT, VAT_BY_ITEMS, VAT_AMOUNT, VAT_5, VAT_ZERO, TAX, TAX_BY_ITEMS, TAX_AMOUNT, TAX_5, TAX_ZERO)
    for account in ('المخرجات - C', 'Output - C', 'Other costs - C')
] + [on(account, vat) for vat in (NO_NAME, NO_NAME_BY_ITEMS) for account in ('المخرجات - C', 'Output - C')]
CHARGES = (
    *(DELIVERY, DELIVERY_WITH_VAT, COURIER, COURIER_WITH_TAX, OUTSIDE_VAT, SERVICE, SERVICE_BEFORE_VAT, SERVICE_15),
    *(SERVICE_15_BEFORE_TAX, SERVICE_15_BEFORE_VAT, RETENTION_BEFORE_VAT, TOBACCO, TOBACCO_BY_ITEMS, EXCISE, MUNICIPAL),
)
CASES += [
    (f'{title(vat)} / {title(charge)}', [vat, charge], charge['tax_amount']) for vat in WAYS for charge in CHARGES
]

#: And beside a 0% row, for the goods that are exempt: nothing of the VAT is lost
CASES += [
    (f'{title(vat)} / {title(zero)} at nothing', [vat, zero], 0)
    for vat in WAYS
    for zero in (VAT_ZERO, on('Dues - C', TAX_ZERO), on('Other costs - C', TAX_ZERO))
]

#: Two rows of VAT on two accounts: both say so, or neither does and both accounts are typed Tax
SAY_SO = (VAT, VAT_BY_ITEMS, VAT_AMOUNT, VAT_5, TAX)
DO_NOT = (TAX_BY_ITEMS, TAX_AMOUNT, NO_NAME, NO_NAME_BY_ITEMS)
CASES += [
    (f'{title(vat)} / {title(second)} too', [vat, second], 0)
    for first, seconds in (((*SAY_SO, *(on('Output - C', vat) for vat in SAY_SO)), SAY_SO), (DO_NOT, DO_NOT))
    for vat in first
    for second in (on('Duties - C', second) for second in seconds)
]

#: Beside a charge that says a tax too: what says VAT is surer
CASES += [
    (f'{title(vat)} / {title(charge)}, which is said to be both', [vat, charge], charge['tax_amount'])
    for vat in (*SAY_SO, *(on('Output - C', vat) for vat in SAY_SO))
    for charge in (SERVICE_15_AND_TAX, SERVICE_TAX_15, on('Duties - C', SERVICE_TAX_15))
]

#: Beside a charge whose name the rule does not know: the surer the VAT, the more it is told from
CASES += [
    (f'{title(vat)} / {title(charge)}, a name of its own', [vat, charge], charge['tax_amount'])
    for vat, charge in (
        *((vat, row('Cover VAT', 'Sales - C', 10.0)) for vat in (VAT, TAX_AMOUNT)),
        *(
            (vat, on('Duties - C', charge))
            for vat in (VAT, on('Output - C', VAT_AMOUNT))
            for charge in (
                CITY_TAX,
                COVER_15,
                row('City tax', 'Duties - C', 20.0, 0),
                row('Cover', 'Duties - C', 20.0, 0),
            )
        ),
        (on('Other costs - C', VAT_AMOUNT), CITY_TAX),
        (on('Other costs - C', TAX_AMOUNT), PACKING_WITH_TAX),
        *((on(account, TAX_5), PACKING_WITH_TAX) for account in ('المخرجات - C', 'Output - C', 'Sales - C')),
        (on('Output - C', TAX_AMOUNT), COVER_15),
        (on('Output - C', NO_NAME), row('Cover', 'Dues - C', 20.0, 0)),
        (on('Output - C', NO_NAME_BY_ITEMS), row('City tax 5%', 'Dues - C', 3.75, 5)),
        (on('Output - C', NO_NAME_BY_ITEMS), row('City tax 5%', 'Duties - C', 3.75, 5)),
        (on('Output - C', NO_NAME_BY_ITEMS), row('City tax 5%', 'Sales - C', 3.75, 5)),
        (on('Output - C', NO_NAME_BY_ITEMS), on('Sales - C', CITY_TAX)),
        *((on(account, VAT_ZERO), on('Duties - C', COVER)) for account in ('المخرجات - C', 'Output - C', 'Sales - C')),
        (NO_NAME_AMOUNT, COVER),
        (NO_NAME_AMOUNT, on('Sales - C', COVER_15)),
        (NO_NAME_AMOUNT, row('Cover', 'Sales - C', 20.0, 0)),
    )
]


def names(text):
    return [name.strip() for line in text.strip().splitlines() for name in line.split('|')]


#: What a row may be called. On a liability, one that says VAT or tax is surer than 15% with no name, so these are VAT. In
#: the last three lines, what it says of the tax comes after its own name, or is its only name
IS_VAT = """
القيمه المضافه | قيمة مضافة | ضريبه | ضرائب | الرسوم الضريبية | المبلغ الضريبي | ضريبة الشحن | ض.ق.م | ض ق م | ض.ق.م15%
V.A.T. 15% | Value-added | value added | OutputVAT | OutputVat | VATPayable | VatPayable | OUTPUTVAT | KSAVat 15%
vat_15 | Tax | Taxes | VAT on delivery | VAT on tobacco
ضريبة القيمة المضافة على المبيعات الخاضعة للضريبة | ضريبة القيمة المضافة على رسوم التوصيل | VAT (included) | Incl. VAT
رسوم ضريبة القيمة المضافة | شامل ضريبة القيمة المضافة | مبيعات معدات ضريبة القيمة المضافة | Main Northern VAT
مجمع ضريبة القيمة المضافة | Output (VAT 15%)
"""
CASES += [(f'«{name}» is VAT', [row(name, 'Output - C', 11.25), COVER_15], 9) for name in names(IS_VAT)]
#: These hold the letters of it, and are not
CASES += [
    (f'«{name}» is not', [on('Output - C', TAX_AMOUNT), row(name, 'Dues - C', 10.0)], 10)
    for name in names('Private van | Cravat box | Vatika oil | Vatable delivery | RENOVATION | Taxi')
]
#: These speak of it. «تغليف» and "Packing" are names that the rule does not know
SPEAKS_OF_IT = """
تغليف شامل ضريبة القيمة المضافة | تغليف الهدايا الشامل للضريبة | تغليف مشمول الضريبة | تغليف متضمن الضريبة | تغليف يشمل الضريبة
تغليف (الضريبة مشمولة) | تغليف (الضريبة شاملة) | تغليف خاضع للضريبة | تغليف يخضع للضريبة | تغليف معفى من الضريبة | تغليف لا ضريبة عليه
تغليف قبل الضريبة | تغليف بعد الضريبة | تغليف بدون ضريبة | تغليف دون ضريبة | تغليف بلا ضريبة | تغليف غير محمل بالضريبة
تغليف مع الضريبة | تغليف خارج نطاق الضريبة | تغليف بما فيه الضريبة | تغليف + ضريبة | تغليف زائد الضريبة
تغليف عدا الضريبة | تغليف باستثناء الضريبة | تغليف بخلاف الضريبة | تغليف ويخضع للضريبة
Packing inc VAT | Packing incl. VAT | PACKING INCL. VAT | Packing including VAT | Packing (VAT included) | Packing with VAT
Packing ex VAT | Packing exc VAT | Packing excl. VAT | Packing excluding VAT | Packing (VAT excl.) | Packing without VAT
Packing before VAT | Packing after VAT | Packing outside VAT | Packing exempt from VAT | Packing exempted from VAT
Packing subject to VAT | Packing (no VAT) | Packing not under VAT | Packing, non-VAT | Packing plus VAT
"""
CASES += [(f'«{name}» speaks of it', [TAX_AMOUNT, row(name, 'Duties - C', 10.0)], 10) for name in names(SPEAKS_OF_IT)]
# A fee that is not subject to the tax is a charge on the account of the 0% row too
NOT_SUBJECT_TO_IT = """
رسوم حكومية غير خاضعة لضريبة القيمة المضافة | رسوم حكومية غير  خاضعة للضريبة | الرسوم الحكومية غير الخاضعة للضريبة
رسوم حكومية الغير خاضعة للضريبة | رسوم حكومية لا تخضع للضريبة | رسوم حكومية مستردة ولا تخضع للضريبة
رسوم بلدية ليست خاضعة للضريبة | رسم بلدي ليس خاضعا للضريبة | رسوم بلدية دون أن تخضع للضريبة
رسوم بلدية بدون أن تخضع للضريبة | Government fee, not subject to VAT | Government fee, no longer subject to VAT
Government fee, never subject to VAT | Government fee, non subject to VAT | Fee for 3 subjects
"""
CASES += [
    (f'«{name}» on the account of the 0% row', [VAT_ZERO, row(name, 'VAT 0% - C', 10.0)], 10)
    for name in names(NOT_SUBJECT_TO_IT)
]
#: These are a charge or another tax on a liability, also with no VAT on the sale
IS_A_CHARGE = """
رسوم إدارية | رسم إضافي | خدمة الطاولة | توصيل | تكلفة الشحن | عمولة | أتعاب | اتعاب | محتجز | Service | Charges | Delivery
Shipping | Freight | Courier | Commission | Retention | Fee | Fees
ضريبة التبغ | ضريبة الدخان | ضريبة الشيشة | ضريبة المعسل | ضريبة انتقائية | ضريبة إنتقائية | ضريبة البلدية
ضريبة الاستقطاع | ضريبة إستقطاع | ضريبة جمركية | ضريبة التصرفات العقارية | Tobacco tax | Shisha tax | Excise tax
Selective tax | Municipality tax | Withholding tax | Customs tax
"""
CASES += [(f'«{name}» is a charge', [row(name, 'Dues - C', 10.0)], 10) for name in names(IS_A_CHARGE)]
CASES += [('«Coffee» is no fee', [row('Coffee', 'Output - C', 11.25)], 0)]
