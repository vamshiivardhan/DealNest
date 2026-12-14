"""Retailer departments mapped to the categories shown in DealNest."""
import json
import re


# Exact labels prevent ingredients and unrelated department names from colliding.
ALIASES = {
    "Fruits & Vegetables": (
        'all fruits vegetables', 'apples pears', 'exotics', 'fresh fruits',
        'fresh vegetables', 'freshly cut sprouts', 'frozen veg', 'fruits vegetables',
        'fruits vegetables aesc fruitsandvegetablescore', 'leafies herbs', 'mangoes melons', 'seasonal',
        'vegetables aesc vegetables',
    ),
    "Meat & Seafood": (
        'chicken', 'chicken meat fish', 'exotic meat', 'fish seafood',
        'fresh meat', 'mutton', 'sausage salami', 'sausage salami ham',
    ),
    "Baby Care": (
        'baby accessories apparel', 'baby bathing needs', 'baby care', 'baby care aesc babycare',
        'baby food', 'baby gifting toys', 'baby hygiene', 'baby skin hair care',
        'baby toddler', 'baby wipes', 'diapers more', 'diapers wipes',
        'diapers wipes aesc diapersandwipes', 'feeding essentials', 'food feeding', 'mom care needs',
        'nursing',
    ),
    "Pet Supplies": (
        'accessories other supplies', 'cat needs', 'diverse pet food', 'dog needs',
        'pet accessories', 'pet grooming',
    ),
    "Beverages": (
        'beverages', 'beverages aesc beverages', 'beverages gift packs', 'coconut water',
        'coffee', 'coffee tea', 'cold coffee ice tea', 'concentrates syrups',
        'dairy lassi shakes more', 'drinks juices', 'energy drinks', 'fruit juice',
        'green flavoured tea', 'herbal drinks', 'herbal infusion', 'hot chocolate',
        'imported beverages', 'lactose free drink', 'lassi shakes more', 'mango drinks',
        'milk drinks', 'pharma herbal drinks', 'pure juices', 'soda mixers',
        'soft drinks', 'syrups', 'tea', 'tea coffee',
        'water ice cubes',
    ),
    "Dairy, Bread & Eggs": (
        'bread pav', 'breads chapatis', 'butter more', 'cheese',
        'condensed milk', 'cream whitener', 'curd yogurt', 'dairy aesc dairy',
        'dairy bread eggs', 'eggs', 'flavoured yogurts', 'milk',
        'milk milk products', 'paneer tofu',
    ),
    "Staples": (
        'atta', 'atta flours sooji', 'baking ingredients', 'batter',
        'batter chutney', 'besan sooji maida', 'cooking oil aesc cookingoil', 'dals aesc dals',
        'dals pulses', 'dates seeds', 'dry fruit gift packs', 'dry fruits',
        'dry fruits aesc dryfruits2', 'dry fruits nuts', 'dry fruits nuts seeds', 'edible oils',
        'flour', 'flours grains aesc floursandgrains4', 'foodgrains oil masala', 'ghee',
        'ghee vanaspati', 'ghee vanaspati aesc gheeandvanaspati', 'herbs seasoning', 'imported noodles pasta',
        'masala spices aesc masalaandspices4', 'masala spices mukhwas', 'millet other flours', 'millets organic',
        'moong masoor', 'noodles', 'noodles pasta vermicelli', 'oil',
        'oil ghee', 'oils ghee masala', 'pasta more', 'pasta noodles aesc pastaandnoodles',
        'poha daliya', 'poha daliya other grains', 'powdered spice', 'pulses aesc pulses3',
        'pulses millets', 'rajma chhole others', 'rice', 'rice atta dal',
        'rice rice products', 'rice rice products aesc riceandriceproducts4', 'sabudana poha murmura', 'salt sugar jaggery',
        'salt sugar jaggery aesc saltsugarjaggery4', 'spices vinegar', 'toor urad chana', 'vermicelli',
        'wheat soya', 'whole spices',
    ),
    "Pantry & Condiments": (
        'asian sauces', 'cooking sauces vinegar', 'dairy peanut butter', 'dips salad dressings',
        'indian chutney pickle', 'instant mixes', 'jam spreads', 'mayonnaise',
        'pastes sauces', 'peanut butter', 'pickles chutney flavouring', 'soup',
        'spread sauces ketchup', 'table sauces', 'tea coffee add ons', 'tomato chilli ketchup',
    ),
    "Snacks": (
        'bakery aesc bakery', 'bhujia mixtures', 'biscuit gift pack', 'biscuits cookies',
        'biscuits cookies aesc biscuitsandcookies', 'breakfast cereals', 'breakfast cereals aesc breakfastcereals', 'breakfast essentials',
        'breakfast foods', 'breakfast mixes', 'cakes rolls', 'cakes rusk more',
        'candies gum', 'chips crisps', 'chips munchies', 'chips namkeens',
        'chocolate gift pack', 'chocolate packs', 'chocolates', 'chocolates candies',
        'chocolates ice cream', 'cookies', 'cream biscuits', 'dessert cake mixes',
        'energy bars', 'flakes kids cereals', 'frozen foods aesc frozenfoods', 'frozen non veg snacks',
        'frozen veg snacks', 'glucose marie', 'gourmet bakery', 'granola',
        'healthy digestive', 'ice cream frozen', 'ice cream frozen dessert', 'imported snacks',
        'indian snacks', 'indian sweets', 'instant foods', 'makhana more',
        'mouth fresheners', 'muesli granola', 'munchies gift packs', 'nachos',
        'namkeen snacks', 'oats', 'papad fryums', 'popcorn',
        'ready to cook aesc readytocook', 'ready to cook eat', 'ready to eat cook', 'rusks wafers',
        'snacks farsans aesc snacksandfarsans', 'snacks munchies', 'sweet salty', 'sweets aesc sweets',
    ),
    "Personal Care": (
        'adult diapers', 'antiseptic liquid', 'bath beauty gifts', 'bath body',
        'bath hand wash', 'bath hygiene grooming', 'bathing', 'bathing needs',
        'bathing soaps', 'beauty hygiene', 'beauty tools accessories', 'body skin care',
        'chyawanprash', 'deo fragrances', 'deodorant talc', 'eye makeup',
        'eyes', 'face', 'face body moisturizers', 'face care',
        'face cleaning', 'face cosmetics', 'face moisturisers', 'face wash',
        'feminine care', 'feminine hygiene', 'fragrance', 'hair care',
        'hair styling treatment', 'handwash', 'hangover cure', 'health and wellness',
        'health food aesc healthfood', 'health ortho supports', 'health safety',
        'health wellness supplements', 'honey chyawanprash', 'hygiene', 'lip cosmetics',
        'lip eye care', 'makeup beauty', 'masks sanitizers', 'mens grooming',
        'nail cosmetics', 'nails lips', 'nutritional supplements', 'oral care',
        'personal care beauty', 'pharma wellness', 'protein and workout supplements', 'protein workout supplements',
        'pure otc', 'sexual wellness', 'shower gels body wash', 'skin care',
        'skin hair care', 'smoking cessation', 'sunscreen', 'womens grooming',
    ),
    "Electronics & Appliances": (
        'appliances', 'audio accessories', 'electric cookware', 'electronic accessories',
        'electronic gifting', 'electronics', 'electronics appliances', 'gas stove',
        'home appliances 216003 1', 'juicers mixers grinders', 'kettles egg boilers', 'kitchen appliances 216005 1',
        'pc electronics', 'toasters sandwich makers',
    ),
    "Clothing & Accessories": (
        'aesc footwear', 'bags more', 'clothing accessories', 'clothing accessories aesc clothingaccessories',
        'fashion', 'fashion accessories', 'footwear', 'furnishing personal wear',
        'jewellery', 'kids innerwear loungewear', 'kids sportwear', 'luggage travel bags',
        'mens ethnic wear', 'mens footwear', 'mens innerwear loungewear', 'mens mens',
        'mens sports wear', 'mens westernwear', 'trolley bags handbags more', 'watches',
        'womens ethnic wear', 'womens footwear', 'womens handbags', 'womens innerwear loungewear',
        'womens western wear',
    ),
    "Books & Stationery": (
        'academic books', 'activity books for adults', 'art craft', 'art craft hobby',
        'arts crafts', 'baby toddler books', 'books', 'books 204003 1',
        'business finance magazines', 'children magazines', 'childrens books', 'comics mangas',
        'health lifestyle magazines', 'fiction books', 'glue tapes', 'magazines', 'news current affairs',
        'non fiction books', 'notebooks diaries', 'notebooks paper products', 'office supplies',
        'pens pencils', 'poetry books', 'school essentials', 'school supplies',
        'stationery', 'writing instruments accessories',
    ),
    "Toys & Recreation": (
        'action figures', 'bedding toys accessories', 'building blocks sets', 'card board tabletop games',
        'cars vehicles', 'dolls accessories', 'guns blasters', 'indoor outdoor play',
        'music instruments accessories', 'novelty toys', 'poker party games', 'pretend playsets',
        'puzzles cubes', 'science learning', 'soft toys', 'sports fitness',
        'toys gifting',
    ),
    "Household": (
        'barware', 'bathroom essentials', 'bottles flasks', 'car bike care',
        'cleaners aesc cleaners', 'cleaning household', 'cleaning tools', 'containers and storage',
        'cookware sets', 'cups mugs and more', 'cutlery', 'cutting chopping',
        'decorative lights lamps', 'detergent fabric care aesc detergentsandfabriccare', 'detergent powder bars', 'dining',
        'dining and serveware', 'dishwashing accessories', 'dishwashing bars tubs', 'dishwashing gels tablets',
        'disinfectants', 'fabric conditioner', 'fabric conditioner additives', 'festive occasion needs',
        'flask bottle tiffin boxes', 'floor surface cleaners', 'flowers leaves', 'flowers plants gardening',
        'food wrapping essentials', 'fresheners', 'garbage bags', 'hardware electricals',
        'home cleaners bathroom needs', 'home cleaning tools', 'home decor', 'home decor 216014 1',
        'home furnishing', 'home furnishing decor', 'home hygiene', 'home improvement',
        'home kitchen aesc homeandkitchencore', 'home needs', 'home utilities', 'home utility organisers',
        'household appliance cleaners', 'household cleaners', 'kitchen accessories', 'kitchen dining',
        'kitchen tools', 'kitchen towels napkins', 'kitchen utilities', 'laundry dishcare',
        'liquid detergents', 'lunch boxes', 'mugs glasses', 'party accessories',
        'party essentials', 'plates cutlery', 'pooja needs aesc poojaneeds', 'repellents',
        'shoe care', 'spiritual religious needs', 'storage containers', 'storage organizers',
        'tissues disposables', 'tissues napkins', 'toilet bathroom cleaners', 'tools accessories',
        'utensil cleaners aesc utensilcleaners', 'vehicle accessories',
    ),
}

# These mixed departments need the product title before choosing a fallback.
DEPARTMENT_DEFAULTS = {
    'bakery cakes dairy': 'Dairy, Bread & Eggs',
    'dairy beverages': 'Dairy, Bread & Eggs',
    'dairy beverages aesc dairyandbeveragescore': 'Dairy, Bread & Eggs',
    'grocery': 'Staples',
    'grocery aesc grocerycore': 'Staples',
    'dmart grocery aesc grocerycore2': 'Staples',
    'eggs meat fish': 'Meat & Seafood',
    'meat eggs': 'Meat & Seafood',
    'snacks branded foods': 'Snacks',
}

# Match the product type ahead of ingredients, flavours and pack descriptions.
TITLE_TYPES = [
    ('Pet Supplies', 'dogs?|puppy|kittens?|cats?|pet food|pet shampoo|pet treats|bird feed'),
    ('Electronics & Appliances', 'trimmer|hair dryer|hair styler|hair straightener|massager|massage gun|power bank'),
    ('Baby Care', 'baby food|infant formula|baby wipes|baby lotion|diapers?'),
    ('Personal Care', 'shampoo|conditioner|face wash|body wash|toothpaste|hair oil|lip balm|sunscreen|soap'),
    ('Household', 'detergent|cleaner|dishwash|chopper|peeler|storage jars?|glass set|glasses|saucers?|lunch box|flasks?|water bottles?|mugs?|hanger|spoons?|towels?|garbage bags?|napkins?|cookware'),
    ('Pantry & Condiments', 'peanut butter|almond butter|sauce|ketchup|pickle|chutney|mayonnaise|jam|honey|vinegar|dressing|spread'),
    ('Snacks', 'ice cream|biscuits?|cookies?|chips|wafers?|cakes?|choco pies?|brownies?|namkeen|bhujia|popcorn|nachos|crackers?|chikki|noodle soup|protein bars?|granola|muesli|nuggets|french fries|aloo tikki'),
    ('Dairy, Bread & Eggs', 'milk chocolate flavoured milk|chocolate milk|chocolate flavoured milk'),
    ('Beverages', 'juice|nectar|drink|cola|soda|lemonade|coconut water|drinking water|sparkling water|tea|coffee|latte|milkshake|hot chocolate'),
    ('Snacks', 'chocolates?|candies|candy|toffee|mithai|laddu|laddoo|halwa|rasgulla'),
    ('Staples', 'atta|maida|besan|flour|rice|dal|dals|dhal|lentils?|pulses|rajma|chana|chickpeas?|ghee|oil|salt|sugar|jaggery|masala|turmeric|jeera|cumin|poha|sooji|rava|millets?|quinoa|almonds?|cashews?|raisins?|pistachios?|dates|vermicelli|pasta|noodles|chilli powder|hing|asafoetida|groundnuts?|peanuts?|soya chunks|moong|badam|kaju|kismis|dhaniya|elaichi|black pepper|anjeer|udid|urad|toor|seeds|rolled oats'),
    ('Meat & Seafood', 'chicken|mutton|prawns?|fish|salmon|tuna|salami|sausage|pork'),
    ('Dairy, Bread & Eggs', 'milk|curd|dahi|paneer|tofu|butter|cheese|breads?|eggs?|yoghurts?|yogurts?|lassi|buttermilk|chapati|pav|fresh cream'),
    ('Fruits & Vegetables', 'onions?|potato(es)?|tomato(es)?|bananas?|apples?|coriander|spinach|capsicum|carrots?|beetroot|cauliflower|cucumber|mango(es)?|oranges?|grapes?|papaya|guava|okra|gourd|brinjal|peas|beans|cabbage'),
]


def normalize(value):
    return re.sub('[^a-z0-9]+', ' ', (value or '').lower()).strip()


LABELS = {alias: group for group, labels in ALIASES.items() for alias in (*labels, normalize(group))}
PATTERNS = [(group, re.compile(r'(^|[^a-z0-9])(' + words + r')($|[^a-z0-9])'))
            for group, words in TITLE_TYPES]


def category_group(raw_category, title=None):
    department = normalize(raw_category)
    if department in LABELS:
        return LABELS[department]
    name = (title or '').lower()
    for group, pattern in PATTERNS:
        if pattern.search(name):
            return group
    return DEPARTMENT_DEFAULTS.get(department, 'Other')


def is_display_category(value):
    return value.strip().lower() in DISPLAY_NAMES


DISPLAY_NAMES = {name.lower() for name in (*ALIASES, 'Other')}


def sql_category(params):
    """Classify before SQL pagination with the same inputs and precedence."""
    label = "trim(regexp_replace(lower(coalesce(c.category,'')), '[^a-z0-9]+', ' ', 'g'))"
    title = "lower(coalesce(nullif(leader.raw_title,''), c.name, ''))"
    params.update(labels=json.dumps(LABELS), defaults=json.dumps(DEPARTMENT_DEFAULTS))
    clauses = []
    for i, (group, pattern) in enumerate(PATTERNS):
        params[f'pattern{i}'] = pattern.pattern
        params[f'group{i}'] = group
        clauses.append(f'WHEN {title} ~ :pattern{i} THEN :group{i}')
    return (f'coalesce(cast(:labels as jsonb) ->> {label}, CASE ' + ' '.join(clauses) +
            f" ELSE cast(:defaults as jsonb) ->> {label} END, 'Other')")
