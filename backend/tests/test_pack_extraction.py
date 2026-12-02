"""Unit tests for pack-size extraction and canonical normalization in DealNest."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db.upsert import (
    format_display_quantity,
    _extract_name_quantity,
    _canonical_quantity,
    _canonical_name,
    _url_quantity,
    canonical_product_key,
    _product_similarity,
)


def test_format_display_quantity():
    assert format_display_quantity("500gm") == "500 g"
    assert format_display_quantity("500 gm") == "500 g"
    assert format_display_quantity("1ltr") == "1 L"
    assert format_display_quantity("1 ltr") == "1 L"
    assert format_display_quantity("1kg") == "1 kg"
    assert format_display_quantity("1.5 kg") == "1.5 kg"
    assert format_display_quantity("750ml") == "750 ml"
    assert format_display_quantity("2.25 l") == "2.25 L"
    assert format_display_quantity("pack of 4") == "Pack of 4"
    assert format_display_quantity("set of 2") == "Pack of 2"
    assert format_display_quantity("200g x 2") == "2 x 200 g"
    assert format_display_quantity("2 x 390 ml") == "2 x 390 ml"
    assert format_display_quantity("6 pieces") == "6 pcs"
    assert format_display_quantity("1 pc") == "1 pc"
    # Should ignore price-per-unit
    assert format_display_quantity("0.50/ml") == ""
    assert format_display_quantity("₹10/100g") == ""
    # Should ignore nutrition claims
    assert format_display_quantity("26 g protein") == ""
    assert format_display_quantity("20g Protein") == ""


def test_url_quantity():
    # BigBasket dotless 3-digit URLs
    assert _url_quantity("https://www.bigbasket.com/pd/1223240/thums-up-soft-drink-225-l/") == "2.25 L"
    assert _url_quantity("https://www.bigbasket.com/pd/265702/sprite-soft-drink-lime-flavoured-125-l-bottle/") == "1.25 L"
    assert _url_quantity("https://www.bigbasket.com/pd/40361380/fortune-sunlite-refined-sunflower-oil-455-kg-jar/") == "4.55 kg"
    # Standard retailer URLs
    assert _url_quantity("https://store1.jiomartjcp.com/product/maggi-hot-sweet-tomato-chilli-sauce-1-kg-mffn2x-7526892") == "1 kg"
    assert _url_quantity("https://store1.jiomartjcp.com/product/aashirvaad-non-sticky-vermicelli-850-g-mffmsh-7504458") == "850 g"


def test_extract_name_quantity():
    name, qty = _extract_name_quantity("Amul Salted Butter (200 g)")
    assert qty == "200 g"
    assert name == "Amul Salted Butter"

    name, qty = _extract_name_quantity("Tata Salt 500gm")
    assert qty == "500 g"
    assert name == "Tata Salt"

    name, qty = _extract_name_quantity("Fortune Sunflower Oil 1ltr")
    assert qty == "1 L"
    assert name == "Fortune Sunflower Oil"

    name, qty = _extract_name_quantity("Aashirvaad Atta 1kg")
    assert qty == "1 kg"
    assert name == "Aashirvaad Atta"

    name, qty = _extract_name_quantity("Maggi Noodles pack of 4")
    assert qty == "Pack of 4"
    assert name == "Maggi Noodles"

    name, qty = _extract_name_quantity("Surf Excel 200g x 2")
    assert qty == "2 x 200 g"
    assert name == "Surf Excel"

    name, qty = _extract_name_quantity("Freshen Eggs Farm Fresh White Eggs (6 pieces)")
    assert qty == "6 pcs"
    assert name == "Freshen Eggs Farm Fresh White Eggs"

    name, qty = _extract_name_quantity("Aashirvaad Superior MP Chakki Atta (100% Atta, 0% Maida) (10 kg) (Godhuma Pindi)")
    assert qty == "10 kg"
    assert name == "Aashirvaad Superior MP Chakki Atta"

    name, qty = _extract_name_quantity("Aashirvaad Superior MP Chakki Atta - l kg (Godhuma Pindi)")
    assert qty == "1 kg"
    assert name == "Aashirvaad Superior MP Chakki Atta"

    name, qty = _extract_name_quantity("Gramiyaa Wood Cold Pressed Groundnut Oil - 500 ml (Verusenaga Nune)")
    assert qty == "500 ml"
    assert name == "Gramiyaa Wood Cold Pressed Groundnut Oil"

    name, qty = _extract_name_quantity("Larah by Borosil Mug Set (Red Striped, 2 x 390 ml) (Opalware)")
    assert qty == "2 x 390 ml"
    assert name == "Larah by Borosil Mug Set (Red Striped)"

    # Ignore protein claims and price-per-unit
    name, qty = _extract_name_quantity("Yoga Bar 26 g Protein Milkshake - Cold Coffee")
    assert qty == ""
    assert "Protein Milkshake" in name


def test_canonical_name_fluff_removal():
    # Packaging fluff: Pouch, Jar, Bottle, Carton, Refill
    assert _canonical_name("Fortune Sunlite Sunflower Oil Pouch") == "fortune sunlite sunflower oil"
    assert _canonical_name("Fortune Sunlite Sunflower Oil Jar") == "fortune sunlite sunflower oil"
    assert _canonical_name("Fortune Sunlite Sunflower Oil Bottle") == "fortune sunlite sunflower oil"
    assert _canonical_name("Comfort Morning Fresh Refill Pouch") == "comfort morning"

    # Processing fluff: vacuum, evaporated, iodised, refined, pasteurised
    assert _canonical_name("Tata Salt Vacuum Evaporated Iodised Salt") == "tata salt"
    assert _canonical_name("Amul Pasteurised Butter") == "amul butter"

    # Marketing fluff: super, saver, combo, trial pack
    assert _canonical_name("Slurrp Farm Pancake Mix Super Saver Combo") == "slurrp farm pancake mix"

    # Slashes and regional notes
    assert _canonical_name("Aashirvaad Atta/Godihittu") == "aashirvaad atta"
    assert _canonical_name("Tata Salt (Uppu)") == "tata salt"


def test_guardrails_prevent_false_matches():
    # 1. Different quantities never share canonical key
    k1 = canonical_product_key("Tata Salt", "1 kg")
    k2 = canonical_product_key("Tata Salt", "500 g")
    assert k1 != k2
    assert k1[1] != k2[1]

    # 2. Known vs unknown quantity never share key
    k_unknown = canonical_product_key("Tata Salt", "")
    assert k1 != k_unknown
    assert k_unknown[1] == ""

    # 3. Flavour/variant conflict blocks similarity
    score = _product_similarity("Amul Salted Butter", "Amul", "Amul Garlic & Herbs Butter", "Amul", quantity_known=True)
    assert score == 0.0

    # 4. Front Load vs Top Load blocks similarity
    score_surf = _product_similarity("Surf Excel Matic Front Load", "Surf Excel", "Surf Excel Matic Top Load", "Surf Excel", quantity_known=True)
    assert score_surf == 0.0


if __name__ == "__main__":
    test_format_display_quantity()
    test_url_quantity()
    test_extract_name_quantity()
    test_canonical_name_fluff_removal()
    test_guardrails_prevent_false_matches()
    print("All unit tests passed successfully!")
