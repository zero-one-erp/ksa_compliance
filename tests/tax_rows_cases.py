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
    'Courier dues - C': ('', 'Liability'),
    'Dues - C': ('', 'Liability'),
    'Retention - C': ('', 'Asset'),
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
SERVICE = row('رسوم خدمة 10%', 'Service - C', 7.5, 10)
SERVICE_BEFORE_VAT = row('رسوم خدمة 10% قبل ضريبة القيمة المضافة', 'Service dues - C', 7.5, 10)
# At the VAT's own rate, of the 60.00 served at a table
SERVICE_15 = row('رسوم خدمة 15%', 'Service dues - C', 9.0, 15)
SERVICE_15_BEFORE_TAX = row('رسوم خدمة 15% قبل الضريبة', 'Service dues - C', 9.0, 15)
SERVICE_15_BEFORE_VAT = row('رسوم خدمة 15% قبل ضريبة القيمة المضافة', 'Service dues - C', 9.0, 15)
RETENTION_BEFORE_VAT = row('محتجز 10% قبل ضريبة القيمة المضافة', 'Retention - C', -7.5, -10)
TOBACCO = row('رسوم التبغ', 'التبغ - C', 10.0)
TOBACCO_BY_ITEMS = row('ضريبة التبغ', 'التبغ - C', 20.0, 0)
EXCISE = row('الضريبة الانتقائية', 'التبغ - C', 10.0)
MUNICIPAL = row('ضريبة البلدية 5%', 'البلدية - C', 3.75, 5)
# Charges with a name that the rule does not know: their account and their rate tell them, where these can
COVER = row('Cover', 'Dues - C', 10.0)
COVER_15 = row('Cover 15%', 'Dues - C', 9.0, 15)
CITY_TAX = row('City tax', 'Dues - C', 10.0)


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
    ('a fee by rate', [VAT_AMOUNT, row('رسوم بلدية 2.5%', 'Courier dues - C', 1.88, 2.5)], 1.88),
    # What reads as a rate and is none
    ('a fee of 15.00 a piece', [on('Output - C', NO_NAME), {**COVER_15, 'charge_type': 'On Item Quantity'}], 9),
    ('an amount that kept a rate', [on('Output - C', NO_NAME), {**COVER_15, 'charge_type': 'Actual'}], 9),
    # No VAT to pay
    ('a delivery and no row for the VAT', [DELIVERY], 10),
    ("a fee on the courier's account and no row for the VAT", [on('Courier dues - C', DELIVERY)], 10),
    ('a tax of its own and no row for the VAT', [MUNICIPAL, COURIER], 13.75),
    ('a service charge and no row for the VAT', [SERVICE], 7.5),
    ('a retention and no row for the VAT', [row('ضمان 10%', 'Dues - C', -7.5, -10)], -7.5),
    ('goods that are exempt by name', [row('مبيعات معفاة من الضريبة', 'Output - C', 0.0, 0), COVER], 10),
    ('goods that are exempt from VAT by name', [row('Sales exempt from VAT', 'Output - C', 0.0, 0), COVER], 10),
    (
        'a delivery at 0% that speaks of the tax',
        [row('توصيل معفى من الضريبة', 'Courier dues - C', 0.0, 0), on('Courier dues - C', DELIVERY)],
        10,
    ),
    # A row on the VAT's own account is VAT; an income or expense account is not the VAT's own, nor is that of a 0% row
    ('VAT on the goods and on the delivery', [on('Output - C', TAX), row('On the delivery', 'Output - C', 1.5)], 0),
    ('VAT and freight on one expense account', [on('Other costs - C', VAT), on('Other costs - C', COVER)], 10),
    ('a fee on the account of the 0% row', [VAT, TAX_ZERO, on('المخرجات 0 - C', COVER)], 10),
    ('two rows with no account yet', [on(None, VAT), on(None, DELIVERY)], 10),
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
    ('«رسوم 15%»', [row('رسوم 15%', 'المخرجات - C', 11.25, 15)], 0),
    ('but not an amount on an income account', [on('Sales - C', COVER)], 10),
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


#: What a row may be called. One that says VAT or tax is surer than 15% with no name, so these are VAT. In the last three
#: lines, what it says of the tax comes after its own name, or is its only name
IS_VAT = """
القيمه المضافه | قيمة مضافة | ضريبه | ضرائب | ض.ق.م | ض ق م | Value-added | value added | OutputVAT | vat_15 | Tax | Taxes
ضريبة القيمة المضافة على المبيعات الخاضعة للضريبة | ضريبة القيمة المضافة على رسوم التوصيل | VAT (included) | Incl. VAT
رسوم ضريبة القيمة المضافة | شامل ضريبة القيمة المضافة | مبيعات معدات ضريبة القيمة المضافة | Main Northern VAT
مجمع ضريبة القيمة المضافة | Output (VAT 15%)
"""
CASES += [(f'«{name}» is VAT', [row(name, 'Output - C', 11.25), COVER_15], 9) for name in names(IS_VAT)]
#: These hold the letters of it, and are not
CASES += [
    (f'«{name}» is not', [on('Output - C', TAX_AMOUNT), row(name, 'Dues - C', 10.0)], 10)
    for name in names('Private van | Cravat box | Vatika oil | RENOVATION | Taxi')
]
#: These speak of it. «تغليف» and "Packing" are names that the rule does not know
SPEAKS_OF_IT = """
تغليف شامل ضريبة القيمة المضافة | تغليف الهدايا الشامل للضريبة | تغليف مشمول الضريبة | تغليف متضمن الضريبة | تغليف يشمل الضريبة
تغليف (الضريبة مشمولة) | تغليف (الضريبة شاملة) | تغليف خاضع للضريبة | تغليف يخضع للضريبة | تغليف معفى من الضريبة
تغليف قبل الضريبة | تغليف بعد الضريبة | تغليف بدون ضريبة | تغليف دون ضريبة | تغليف بلا ضريبة | تغليف غير محمل بالضريبة
تغليف مع الضريبة | تغليف خارج نطاق الضريبة | تغليف بما فيه الضريبة | تغليف + ضريبة
Packing inc VAT | Packing incl. VAT | PACKING INCL. VAT | Packing including VAT | Packing (VAT included) | Packing with VAT
Packing exc VAT | Packing excl. VAT | Packing excluding VAT | Packing (VAT excl.) | Packing without VAT | Packing plus VAT
Packing before VAT | Packing after VAT | Packing outside VAT | Packing exempt from VAT | Packing exempted from VAT
Packing subject to VAT | Packing (no VAT) | Packing not under VAT | Packing, non-VAT
"""
CASES += [(f'«{name}» speaks of it', [TAX_AMOUNT, row(name, 'Duties - C', 10.0)], 10) for name in names(SPEAKS_OF_IT)]
#: These are a charge or another tax, also on an account typed Tax and with no VAT on the sale
IS_A_CHARGE = """
رسوم إدارية | رسم إضافي | خدمة الطاولة | توصيل | شحن | محتجز | Service | Charges | Delivery | Shipping | Freight | Courier
Retention | Fee | Fees | ضريبة التبغ | ضريبة الدخان | ضريبة الشيشة | ضريبة المعسل | ضريبة انتقائية | ضريبة البلدية
ضريبة الاستقطاع | ضريبة جمركية | ضريبة التصرفات العقارية | Tobacco tax | Shisha tax | Excise tax | Selective tax
Municipality tax | Withholding tax | Customs tax
"""
CASES += [(f'«{name}» is a charge', [row(name, 'Duties - C', 10.0)], 10) for name in names(IS_A_CHARGE)]
CASES += [('«Coffee» is no fee', [row('Coffee', 'المخرجات - C', 11.25)], 0)]
