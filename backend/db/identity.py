"""Exact, source-evidenced retail identities shared by imports and comparisons."""
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
import re
import unicodedata


_UNITS = {
    'kg': ('g', 1000), 'kgs': ('g', 1000), 'kilogram': ('g', 1000), 'kilograms': ('g', 1000),
    **dict.fromkeys(('g', 'gm', 'gms', 'gram', 'grams'), ('g', 1)),
    **dict.fromkeys(('l', 'ltr', 'ltrs', 'liter', 'liters', 'litre', 'litres'), ('ml', 1000)),
    **dict.fromkeys(('ml', 'millilitre', 'millilitres', 'milliliter', 'milliliters'), ('ml', 1)),
    **dict.fromkeys(('n', 'pc', 'pcs', 'piece', 'pieces', 'u', 'unit', 'units', 'count'), ('pc', 1)),
}
_UNIT = '(?:' + '|'.join(sorted(_UNITS, key=len, reverse=True)) + ')'
_AMOUNT = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_PACK = re.compile(
    rf'(?:(\d+)\s*[x×]\s*)?({_AMOUNT})\s*({_UNIT})(?:\s*[x×]\s*(\d+))?\b', re.I)
_TITLE_PACK = re.compile(rf'(?<![\w./])(?:{_PACK.pattern}|(?:pack|set)\s+of\s+\d+\b)', re.I)
_PLACEHOLDERS = {'generic', 'unbranded', 'general', 'amazon brand'}
_WORDS = {'pasteurised': 'pasteurized', 'iodised': 'iodized', 'flavoured': 'flavored',
          'flavour': 'flavor', 'yoghurt': 'yogurt', 'fibre': 'fiber', 'colour': 'color',
          'chili': 'chilli', 'biscuits': 'biscuit', 'cookies': 'cookie', 'noodles': 'noodle',
          'homogenised': 'homogenized'}
_ALIAS = re.compile(r'(?:/\s*|\(\s*)(?:uppu|godhuma pindi|kandi pappu|vanta nune|jeedi pappu|'
                    r'jidi pappu|pasupu podi|miriyalu|minapa pappu|senaga pappu|verusenaga nune|'
                    r'sonamasuri biyyam|basmati biyyam|godihittu)\b\s*\)?', re.I)
# Container terms are products themselves in the housewares catalog.
_CONTENT = set('milk oil juice salt atta flour masala rice powder tea coffee ketchup sauce ghee '
               'biscuit cookie noodle shampoo detergent handwash curd paneer sugar dal butter'.split())
_PACKAGING = {'pouch', 'bottle', 'pack', 'jar', 'packet', 'polypack', 'refill'}


@lru_cache(maxsize=8192)
def pack_key(value):
    value = unicodedata.normalize('NFKC', str(value or '')).strip().casefold()
    count = re.fullmatch(r'(?:pack|set)\s+of\s+(\d+)', value)
    if count:
        return (1, Decimal(count[1]), 'pack-count') if int(count[1]) else None
    match = _PACK.fullmatch(value)
    if not match:
        return None
    before, amount, unit, after = match.groups()
    if before and after:
        return None
    base, scale = _UNITS[unit]
    amount = Decimal(amount.replace(',', '')) * scale
    count = int(before or after or 1)
    return (count, amount, base) if amount > 0 and count > 0 else None


def words(value):
    value = unicodedata.normalize('NFKC', str(value or '')).casefold()
    value = re.sub(r"['’‘]", '', value).replace('&', ' and ')
    return re.findall(r'[^\W_]+(?:\.\d+)?|[%+]', value, re.UNICODE)


def source_identity(title, brand, quantity):
    brand_words = words(brand)
    reasons = []
    if not brand_words or ' '.join(brand_words) in _PLACEHOLDERS:
        reasons.append('missing_source_brand')
    pack = pack_key(quantity)
    if pack is None:
        reasons.append('missing_or_ambiguous_source_pack')
    title = unicodedata.normalize('NFKC', title or '')
    for explicit in _TITLE_PACK.finditer(title):
        if pack and pack_key(explicit[0]) != pack:
            reasons.append('conflicting_source_pack')
            break
    title = _TITLE_PACK.sub(' ', _ALIAS.sub(' ', title))
    title = re.sub(r"\s+for traditional dishes\s*$", "", title, flags=re.I)
    tokens = words(title)
    # The Dairy Milk product line is sold as chocolate bars. Some listings
    # append the form to the full branded name, including named flavours.
    if tokens[:3] == ['cadbury', 'dairy', 'milk'] or brand_words[:3] == ['cadbury', 'dairy', 'milk']:
        for suffix in (['milk', 'chocolate', 'bar'], ['chocolate', 'bar'], ['chocolate']):
            if tokens[-len(suffix):] == suffix and tokens[:-len(suffix)] != ['cadbury', 'dairy']:
                tokens = tokens[:-len(suffix)]
                break
    if 'fries' in tokens and tokens[-2:] == ['regular', 'pack']:
        tokens = tokens[:-2]
    if 'masala' in tokens and 'oats' in tokens:
        tokens = [w for w in tokens if w != 'instant']

    if not tokens:
        reasons.append('missing_source_name')
    if reasons:
        return None, reasons
    # Retain sub-brands whether supplied in the title, the brand field, or both.
    name = ' ' + ' '.join(tokens) + ' '
    brand_phrase = ' ' + ' '.join(brand_words) + ' '
    while brand_phrase in name:
        name = name.replace(brand_phrase, ' ')
    tokens = name.split()
    container_goods = {'storage', 'feeding', 'empty', 'reusable', 'steel', 'holder', 'organizer'}
    if set(tokens) & _CONTENT and not set(tokens) & container_goods and pack[2] in {'g', 'ml'}:
        name = re.sub(r'\b(?:tetra (?:pak|pack)|poly pack)\b', ' ', name)
        tokens = [w for w in name.split() if w not in _PACKAGING]
    if 'noodle' in tokens or 'noodles' in tokens:
        tokens = [w for w in tokens if w != 'instant']
    # "Fresh" in a scent or a cream name is a variant. Farm-fresh eggs use it as a qualifier.
    if 'eggs' in tokens:
        tokens = ' '.join(tokens).replace('farm fresh', '').split()
    tokens = [_WORDS.get(w, w) for w in brand_words + tokens]
    # Retailers sometimes repeat a sub-brand as a noun ("Tata Salt ... Salt").
    # Keep order around numbers and positional qualifiers such as "with" or "free".
    if not any(any(c.isdigit() for c in w) or w in {'with', 'without', 'free', 'for', '+', 'to'} for w in tokens):
        tokens = sorted(set(tokens))
    key = [brand_words[0], tokens, pack[0], format(pack[1].normalize(), 'f'), pack[2]]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest(), []


def identity(listing):
    return source_identity(listing.raw_title, listing.source_brand, listing.source_quantity)
