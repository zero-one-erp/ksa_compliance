"""Which rows of a sale's taxes table are its VAT, and which are other charges: a delivery, a service charge, a fee.

ERPNext keeps them in one table and adds them up into one total, so whatever states that total as the VAT says 21.25 for
11.25 of VAT and a delivery charge of 10.00.

This file is the same to the byte in ksa_compliance (tax_rows.py: the VAT in the Phase 1 QR code) and in zerone_print
(printing/tax_rows.py: the VAT on the paper), so that a paper and its QR code say one VAT. Change both in one round.
"""

import re

import frappe
from frappe.utils import flt

# What a row calls itself, in its description or its account's name. VAT is a word of its own, or a part of one that its
# capitals tell («InputVAT», «OutputVat», «OUTPUTVAT»): «Private delivery» and «Renovation» hold «vat».
SAYS_VAT = re.compile(
    r'(?<![A-Z])V(?:AT|at(?![a-z]))|V(?:AT|at)(?![A-Za-z])|(?i:(?<![a-z])v\.?a\.?t(?![a-z])|value[ -]added)'
    r'|قيم[ةه]\s+(?:ال)?مضاف[ةه]|(?<!\w)ض[\s.]+ق[\s.]+م(?![^\W\d])'
)
SAYS_TAX = re.compile(r'ضريب|ضرائب|(?i:(?<![a-z])tax(?:es)?(?![a-z]))')
# A tax of its own beside the VAT, and what a shop charges for.
ANOTHER_TAX = re.compile(
    r'تبغ|دخان|شيش|معسل|نتقائي|بلدي|ستقطاع|جمرك|تصرفات'
    r'|(?i:tobacco|shisha|excise|selective|municip|withh|customs)'
)
A_CHARGE = re.compile(
    ANOTHER_TAX.pattern + r'|رسوم|رسم|خدم|توصيل|شحن|عمول[ةها]|تعاب|محتجز'
    r'|(?i:service|charge|deliver|shipp|freight|courier|commission|retention|(?<![a-z])fees?(?![a-z]))'
)
# Where a row stops naming itself and speaks of the tax: «رسوم توصيل | شاملة ضريبة القيمة المضافة», «محتجز 10% | قبل
# الضريبة», "Delivery | incl. VAT", "Delivery | (VAT included)".
SPEAKS_OF_IT = re.compile(
    r'(?<=\w)\W*(?:\+|\((?=[^)]*(?:شامل|مشمول|(?i:incl|excl)))|(?<!\w)و?(?:'
    r'(?:ال)?(?:شامل|مشمول|خاضع|معف)|[متي]تضمن|[تي](?:شمل|خضع)'
    r'|(?:قبل|بعد|بدون|دون|بلا|لا|غير|عدا|باستثناء|بخلاف|زائد|مع|خارج|بما)(?!\w)'
    r'|(?i:inc(?:lu?\w*)?|exc?(?:lu?\w*)?|before|after|with(?:out)?|outside|exempt\w*|subject|plus|no[nt]?)(?!\w)))'
)
# What is subject to the tax may be the VAT on what it names: «خدمات خاضعة للضريبة». Not where a word before that denies
# it: «غير خاضعة», "no longer subject".
SUBJECT_TO_IT = re.compile(
    r'(?:(?!(?<!\w)و?(?:(?:ال)?غير|لا|ليست?|ب?دون|(?i:non|not|never|no longer))(?!\w)).)*?'
    r'(?:خاضع|[تي]خضع|(?i:subject(?!\w)))',
    re.DOTALL,
)
# Saudi Arabia's VAT, in percent.
VAT_RATE = 15
AT_ZERO = 'a tax at 0%'
# How surely a row is the VAT: by what it says, and by its account (one typed Tax; another balance-sheet account; an
# income or expense account, where a shop keeps its charges). A document's highest are its VAT, unless they are 0.
SIGNS = {
    'VAT': (12, 12, 10),  # «VAT 15%», «ضريبة 15%», or «ضريبة القيمة المضافة» as a web shop's order brings it: an amount
    'tax': (11, 9, 6),  # «ضريبة»: an amount
    'tax and a charge': (11, 9, 2),  # «ضريبة الشحن», or «رسوم خدمة 15%، الضريبة مشمولة»
    'the rate': (11, 8, 2),  # 15%, with no name for it
    "the items' rates": (11, 7, 2),  # what an item's own template adds, with no name for it
    'tax at another rate': (6, 6, 6),  # «ضريبة 5%»
    'speaks of it': (5, 3, 0),  # «المبيعات الخاضعة للضريبة»: an amount
    AT_ZERO: (4, 4, 4),  # the VAT of an exempt sale, where no row is surer
    'no name': (3, 2, 0),  # an amount, or another rate
    'a charge': (1, 0, 0),  # on a tax account with nothing surer beside it, it stays in the VAT, as it was
}


def split(rows) -> tuple[list, list]:
    """(the VAT rows, the other charges). The VAT is the rows most surely so on this document (``SIGNS``) and the tax's
    rows at 0%. On their own account, one typed Tax or another of the balance sheet, it is every other row too that is no
    charge by its name and its rate. The rest are charges."""
    names = _names(rows)
    said = [says(row, name) for row, name in zip(rows, names)]
    signs = [SIGNS[words][_place(row)] for row, words in zip(rows, said)]
    best = max(signs, default=0) or None
    own = {row.get('account_head') for row, found in zip(rows, signs) if found == best and _place(row) < 2} - {None, ''}
    vat, charges = [], []
    for row, name, words, found in zip(rows, names, said, signs):
        # What says VAT on the VAT's own account is VAT also below 0: some of it is taken back
        on_it = row.get('account_head') in own and (words != 'a charge' or name in ('VAT', 'tax'))
        (vat if found == best or on_it or words == AT_ZERO else charges).append(row)
    return vat, charges


def says(row, name) -> str:
    """What a row says it is (a key of ``SIGNS``): by its name, and by its rate or its amount alone."""
    rate = flt(row.get('rate')) if _by_rate(row) else None
    speaks = not name and (SAYS_VAT.search(_words(row)) or SAYS_TAX.search(_words(row)))
    if rate == 0 and not flt(row.get('tax_amount')):
        # It takes nothing, so what it speaks of is itself: «مبيعات معفاة من الضريبة»
        return AT_ZERO if name in ('VAT', 'tax', 'tax and a charge') or speaks else name or 'no name'
    if rate and rate < 0:
        return 'a charge'  # what is held back, though it may speak of the VAT
    if name == 'tax' and rate:
        return 'VAT' if rate == VAT_RATE else 'tax at another rate'
    if name == 'tax and a charge' and rate and rate != VAT_RATE:
        return 'a charge'  # «ضريبة خدمة 10%»
    if name == 'a charge' and rate == VAT_RATE:
        return 'no name'  # «رسوم 15%» with nothing better beside it: a shop may call its VAT so
    return name or {VAT_RATE: 'the rate', 0: "the items' rates", None: speaks and 'speaks of it'}.get(rate) or 'no name'


def has_a_vat_rate(row) -> bool:
    """Whether a VAT row is known by more than the word «ضريبة» or its account: it says VAT, or it is at the VAT's rate,
    at its items' own or at 0%. Only such a row's rate, and its share of each line, are the VAT's to print."""
    return bool(SAYS_VAT.search(_words(row))) or (_by_rate(row) and flt(row.get('rate')) in (0, VAT_RATE))


def amount(row) -> float:
    """What a row adds to the bill: after the discount, also when that took the whole bill (0 is an amount, not missing)."""
    after = row.get('tax_amount_after_discount_amount')
    return flt(row.get('tax_amount') if after is None else after)


def _names(rows) -> list:
    """What each row calls itself, in its description and its account's name. But a shop may keep its fees on the VAT's own
    account, whose name is not theirs: a row that its description calls a charge goes by that alone, where another row
    there is not called so by its own. One that is subject to the tax may be the VAT on it (``SUBJECT_TO_IT``): it does so
    only where another row there is surer than such words."""
    called = [_called(row.get('description')) for row in rows]
    named = {row.get('account_head') for row, name in zip(rows, called) if name != 'a charge'}
    sure = {
        row.get('account_head')
        for row, name in zip(rows, called)
        if SIGNS[says(row, name)][0] > SIGNS['speaks of it'][0]
    }
    names = []
    for row, name in zip(rows, called):
        words, head = str(row.get('description') or ''), row.get('account_head')
        a_fee = name == 'a charge' and head in (sure if SUBJECT_TO_IT.match(words) else named)
        names.append(name if a_fee else _called(words, head))
    return names


def _called(*texts) -> str:
    """'VAT', 'tax', 'tax and a charge' or 'a charge', or '' where the words do not tell."""
    own = ' '.join(SPEAKS_OF_IT.split(str(text or ''), maxsplit=1)[0] for text in texts)
    if SAYS_VAT.search(own):
        return 'VAT'
    if SAYS_TAX.search(own) and not ANOTHER_TAX.search(own):
        return 'tax and a charge' if A_CHARGE.search(own) else 'tax'
    return 'a charge' if A_CHARGE.search(own) else ''


def _place(row) -> int:
    """Where a row's account stands: the column of ``SIGNS``."""
    head = row.get('account_head')
    if not head:
        return 1
    if frappe.get_cached_value('Account', head, 'account_type') == 'Tax':
        return 0
    return 2 if frappe.get_cached_value('Account', head, 'root_type') in ('Income', 'Expense') else 1


def _words(row) -> str:
    return ' '.join(_texts(row))


def _texts(row) -> list:
    return [str(row.get(field) or '') for field in ('description', 'account_head')]


def _by_rate(row) -> bool:
    return row.get('charge_type') not in ('Actual', 'On Item Quantity')
