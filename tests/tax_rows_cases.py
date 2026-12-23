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
    'Retention - C': ('', 'Asset'),
    'Service dues - C': ('Chargeable', 'Liability'),
    'Delivery - C': ('Income Account', 'Income'),
    'Service - C': ('Income Account', 'Income'),
    'Freight - C': ('Chargeable', 'Expense'),
    'Other costs - C': ('', 'Expense'),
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


VAT = row('KSA VAT 15%', 'VAT 15% - C', 11.25, 15)
VAT_AMOUNT = row('ضريبة القيمة المضافة', 'المخرجات - C', 11.25)
VAT_COST = row('VAT 15%', 'Other costs - C', 11.25, 15)
VAT_ZERO = row('VAT 0%', 'VAT 0% - C', 0.0, 0)
TAX = row('ضريبة 15%', 'المخرجات - C', 11.25, 15)
TAX_AMOUNT = row('ضريبة', 'المخرجات - C', 11.25)
TAX_ZERO = row('ضريبة صفرية', 'المخرجات 0 - C', 0.0, 0)
NO_NAME = row('Output', 'Output - C', 11.25, 15)
BY_ITEMS = row('Output', 'المخرجات - C', 11.25, 0)
TAX_BY_ITEMS = row('ضريبة الأصناف', 'المخرجات - C', 11.25, 0)
DELIVERY = row('رسوم توصيل', 'Delivery - C', 10.0)
DELIVERY_WITH_VAT = row('رسوم توصيل شاملة ضريبة القيمة المضافة', 'Delivery - C', 10.0)
COURIER = row('Private courier', 'Courier dues - C', 10.0)
COURIER_WITH_TAX = row('رسوم شحن شاملة الضريبة', 'Courier dues - C', 10.0)
OUTSIDE_VAT = row('رسوم حكومية غير خاضعة لضريبة القيمة المضافة', 'Courier dues - C', 10.0)
SERVICE = row('رسوم خدمة 10%', 'Service - C', 7.5, 10)
SERVICE_BEFORE_VAT = row('رسوم خدمة 10% قبل ضريبة القيمة المضافة', 'Service dues - C', 7.5, 10)
# At the VAT's own rate, of the 60.00 served at a table: were it 11.25 too, nothing here would tell it from the VAT
SERVICE_15 = row('رسوم خدمة 15%', 'Service dues - C', 9.0, 15)
SERVICE_15_BEFORE_TAX = row('رسوم خدمة 15% قبل الضريبة', 'Service dues - C', 9.0, 15)
SERVICE_15_BEFORE_VAT = row('رسوم خدمة 15% قبل ضريبة القيمة المضافة', 'Service dues - C', 9.0, 15)
RETENTION_BEFORE_VAT = row('محتجز 10% قبل ضريبة القيمة المضافة', 'Retention - C', -7.5, -10)
TOBACCO = row('رسوم التبغ', 'التبغ - C', 10.0)
TOBACCO_BY_ITEMS = row('رسوم التبغ', 'التبغ - C', 20.0, 0)
EXCISE = row('الضريبة الانتقائية', 'التبغ - C', 10.0)
MUNICIPAL = row('ضريبة البلدية 5%', 'البلدية - C', 3.75, 5)


def on(account, tax):
    return {**tax, 'account_head': account}


def income(tax):
    return on('Service - C', tax)


#: (the sale, its rows, what they add up to beside the VAT)
CASES = [
    ('VAT alone', [VAT], 0),
    ('no row at all', [], 0),
    # Beside VAT that is named and at its rate, everything else is a charge
    ('a delivery', [VAT, DELIVERY], 10),
    (
        'a delivery that is itself taxed',
        [DELIVERY, row('VAT 15%', 'VAT 15% - C', 12.75, 15, charge_type='On Previous Row Total')],
        10,
    ),
    ('two charges', [VAT, DELIVERY, row('Freight', 'Freight - C', 2.5)], 12.5),
    ('a delivery at 0%, and one that is paid', [VAT, row('رسوم توصيل 0%', 'Delivery - C', 0.0, 0), DELIVERY], 10),
    ('a delivery that says it includes VAT', [VAT, DELIVERY_WITH_VAT], 10),
    ('a fee that says it is outside VAT', [VAT, OUTSIDE_VAT], 10),
    ('a service charge', [SERVICE, VAT], 7.5),
    ('a retention', [VAT, row('Retention 10%', 'Retention - C', -7.5, -10)], -7.5),
    ('a tax withheld', [VAT, row('ضريبة الاستقطاع', 'المخرجات - C', -3.75)], -3.75),
    # VAT that only says «ضريبة»
    ('«ضريبة» and a delivery', [TAX, DELIVERY], 10),
    ('«ضريبة» and a fee on a tax account', [TAX, TOBACCO], 10),
    ('«ضريبة» and a tax at another rate', [TAX, MUNICIPAL], 3.75),
    ('«ضريبة» and a fee by rate', [TAX, row('رسوم بلدية 2.5%', 'Courier dues - C', 1.88, 2.5)], 1.88),
    ('«ضريبة» and a service charge at the rate of VAT', [TAX, SERVICE_15], 9),
    # VAT with an amount alone, as a web shop's order brings it
    ('an amount of VAT and a fee by rate', [VAT_AMOUNT, row('رسوم بلدية 2.5%', 'Courier dues - C', 1.88, 2.5)], 1.88),
    ('an amount of VAT and a delivery that says it includes VAT', [VAT_AMOUNT, DELIVERY_WITH_VAT], 10),
    ('an amount of VAT and a courier that says it includes tax', [VAT_AMOUNT, COURIER_WITH_TAX], 10),
    (
        'an amount of VAT and a fee of 15.00 a piece',
        [on('Output - C', VAT_AMOUNT), row('أكياس', 'Courier dues - C', 15.0, 15, charge_type='On Item Quantity')],
        15,
    ),
    (
        'an amount of VAT and an amount that kept a rate',
        [on('Output - C', VAT_AMOUNT), row('شحن', 'Courier dues - C', 10.0, 15, charge_type='Actual')],
        10,
    ),
    ('«ضريبة» with an amount alone', [TAX_AMOUNT, TOBACCO], 10),
    # The words: ه for ة, «ض.ق.م», «ضرائب», English, VAT inside a name; and «vat» inside a word that is no VAT
    ('«القيمه المضافه»', [row('القيمه المضافه', 'المخرجات - C', 11.25), COURIER_WITH_TAX], 10),
    ('«ضريبه»', [row('ضريبه', 'المخرجات - C', 11.25), TOBACCO], 10),
    ('«ضرائب»', [row('ضرائب', 'المخرجات - C', 11.25), TOBACCO], 10),
    ('«ض.ق.م»', [row('ض.ق.م', 'المخرجات - C', 11.25), COURIER_WITH_TAX], 10),
    ('«Value-added»', [row('Value-added', 'المخرجات - C', 11.25), COURIER_WITH_TAX], 10),
    ('«OutputVAT»', [row('OutputVAT', 'المخرجات - C', 11.25), COURIER_WITH_TAX], 10),
    ('«vat_15»', [row('vat_15', 'المخرجات - C', 11.25), COURIER_WITH_TAX], 10),
    ('«Taxes»', [row('Taxes', 'المخرجات - C', 11.25), TOBACCO], 10),
    ('a private courier', [on('Output - C', TAX_AMOUNT), COURIER], 10),
    ('a cravat', [on('Output - C', TAX_AMOUNT), row('Cravat box', 'Courier dues - C', 10.0)], 10),
    ('renovation, in capitals', [on('Output - C', TAX_AMOUNT), row('RENOVATION', 'Courier dues - C', 10.0)], 10),
    ('a taxi', [row('Output', 'المخرجات - C', 11.25), row('Taxi', 'Courier dues - C', 10.0)], 10),
    # VAT known by its rate alone
    ('15% with no name for it', [NO_NAME, TOBACCO], 10),
    (
        '15% with no name for it, on a tax account among the expenses',
        [row('Output', 'Duties - C', 11.25, 15), SERVICE],
        7.5,
    ),
    # What an item's own template adds: a row at 0 with an amount, or at 0 with nothing
    ("the items' own rates", [row('VAT 15%', 'VAT 15% - C', 11.25, 0), VAT_ZERO, OUTSIDE_VAT], 10),
    ("the items' own rates, with no name for it", [row('Output', 'Output - C', 11.25, 0), TOBACCO], 10),
    ('goods at 15% and at 0%', [TAX, VAT_ZERO], 0),
    ('goods at 15%, an amount alone, and at 0%', [TAX_AMOUNT, VAT_ZERO], 0),
    # No VAT to pay
    ('an exempt sale and a delivery', [VAT_ZERO, DELIVERY], 10),
    ('an exempt sale and a fee on a tax account', [TAX_ZERO, TOBACCO], 10),
    ('an exempt sale and a tax at another rate', [VAT_ZERO, MUNICIPAL], 3.75),
    ('a delivery and no row for the VAT', [DELIVERY], 10),
    ('freight on an expense account and no row for the VAT', [row('Freight', 'Freight - C', 10.0)], 10),
    ('a service charge and no row for the VAT', [SERVICE], 7.5),
    # VAT kept on an expense account, where a freight charge is kept too
    ('VAT on an expense account and a fee on a tax account', [VAT_COST, TOBACCO], 10),
    ('VAT on an expense account, goods at 0% and a service charge', [VAT_COST, TAX_ZERO, SERVICE], 7.5),
    ('«ضريبة 15%» on an expense account', [row('ضريبة 15%', 'Other costs - C', 11.25, 15), TOBACCO], 10),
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
    # Two rows of VAT, on one account and on two
    ('VAT on the goods and on the delivery', [on('Output - C', VAT), row('VAT on delivery', 'Output - C', 1.5)], 0),
    ('VAT at 15% and at 5%', [VAT, row('VAT 5%', 'المخرجات - C', 3.75, 5)], 0),
    ('VAT and «ضريبة»', [VAT, TAX], 0),
    ('VAT at 15%, and an amount of VAT', [VAT, row('VAT on delivery', 'المخرجات - C', 1.5)], 0),
    ('VAT at 15%, and 15% with no name for it', [on('Output - C', VAT), on('Duties - C', NO_NAME)], 0),
    ('an amount of VAT and goods at 0%', [on('Output - C', VAT_AMOUNT), on('Retention - C', TAX_ZERO)], 0),
    ('goods at 15%, and at 0% on an expense account', [VAT, on('Other costs - C', TAX_ZERO)], 0),
    # Nothing says what these are, and nothing on the sale is VAT more surely: they stay in it, as they were
    ('an amount with no name for it', [row('Output', 'Output - C', 11.25)], 0),
    ('«Tax» with an amount alone on an expense account', [row('Tax 15%', 'Other costs - C', 11.25)], 0),
]

# How the VAT is told from a charge that looks like it: one that speaks of VAT itself, one at 15%, a fee on a tax account.
# Each VAT row as a shop may keep it, the surest first, and the charges it is told from.
CASES += [
    (
        f'{vat["description"]}, {vat["account_head"]} / {charge["description"]}, {charge["account_head"]}',
        [vat, charge],
        charge['tax_amount'],
    )
    for vat, charges in (
        (
            VAT,
            (
                *(SERVICE_BEFORE_VAT, SERVICE_15, SERVICE_15_BEFORE_TAX, SERVICE_15_BEFORE_VAT, RETENTION_BEFORE_VAT),
                *map(income, (SERVICE_BEFORE_VAT, SERVICE_15, SERVICE_15_BEFORE_TAX, SERVICE_15_BEFORE_VAT)),
                on('المخرجات - C', RETENTION_BEFORE_VAT),
                on('المخرجات - C', SERVICE_15),
            ),
        ),
        (
            VAT_AMOUNT,
            (OUTSIDE_VAT, SERVICE_15, SERVICE_15_BEFORE_TAX, income(SERVICE_15_BEFORE_VAT), TOBACCO_BY_ITEMS),
        ),
        (on('Output - C', VAT), (SERVICE_15_BEFORE_TAX, EXCISE, TOBACCO_BY_ITEMS, OUTSIDE_VAT)),
        (on('Output - C', TAX), (SERVICE_15, EXCISE, TOBACCO_BY_ITEMS, OUTSIDE_VAT)),
        (VAT_COST, (SERVICE_15, EXCISE, TOBACCO_BY_ITEMS, OUTSIDE_VAT, DELIVERY_WITH_VAT)),
        (
            TAX_AMOUNT,
            (
                *(OUTSIDE_VAT, SERVICE_15, SERVICE_BEFORE_VAT, RETENTION_BEFORE_VAT, TOBACCO_BY_ITEMS),
                *map(income, (DELIVERY_WITH_VAT, COURIER_WITH_TAX, SERVICE_15_BEFORE_TAX, TOBACCO_BY_ITEMS)),
                on('Courier dues - C', TOBACCO_BY_ITEMS),
            ),
        ),
        (NO_NAME, (OUTSIDE_VAT, TOBACCO_BY_ITEMS)),
        (row('VAT 15%', 'Output - C', 11.25, 0), (SERVICE_15,)),
        (TAX_BY_ITEMS, (TOBACCO_BY_ITEMS,)),
        (BY_ITEMS, (OUTSIDE_VAT, COURIER_WITH_TAX, TOBACCO)),
        (VAT_ZERO, (OUTSIDE_VAT, SERVICE_BEFORE_VAT, income(DELIVERY_WITH_VAT), income(SERVICE_15_BEFORE_TAX))),
        (on('Output - C', VAT_AMOUNT), (COURIER_WITH_TAX, SERVICE_BEFORE_VAT, RETENTION_BEFORE_VAT)),
        (
            on('Output - C', TAX_AMOUNT),
            (
                *(SERVICE_BEFORE_VAT, RETENTION_BEFORE_VAT),
                *map(
                    income, (DELIVERY_WITH_VAT, COURIER_WITH_TAX, SERVICE_BEFORE_VAT, SERVICE_15_BEFORE_TAX, MUNICIPAL)
                ),
            ),
        ),
        (on('Output - C', TAX_ZERO), (SERVICE_BEFORE_VAT, income(DELIVERY_WITH_VAT))),
        (on('Other costs - C', TAX_ZERO), (SERVICE_BEFORE_VAT, income(DELIVERY_WITH_VAT))),
        (row('VAT 5%', 'Output - C', 3.75, 5), (TOBACCO, MUNICIPAL)),
        (row('VAT 5%', 'Other costs - C', 3.75, 5), (TOBACCO, MUNICIPAL)),
        (on('Other costs - C', VAT_AMOUNT), (TOBACCO, MUNICIPAL)),
        (on('Other costs - C', SERVICE_15_BEFORE_TAX), (TOBACCO, MUNICIPAL)),
        # Nothing on these sales is VAT more surely: they stay in it, as they were
        (MUNICIPAL, (COURIER,)),
        (on('Output - C', MUNICIPAL), (COURIER,)),
        (on('Other costs - C', MUNICIPAL), (COURIER,)),
        (on('Other costs - C', TAX_AMOUNT), (COURIER,)),
    )
    for charge in charges
]
CASES += [
    ('a service charge at 15% and no row for the VAT', [income(SERVICE_15)], 9),
    ("a fee by the items' own templates and no row for the VAT", [income(TOBACCO_BY_ITEMS)], 20),
]
