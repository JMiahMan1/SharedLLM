#!/usr/bin/env python3
"""Add flavor profiles and culinary uses to plant seed catalog."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG_DIR = ROOT / "data" / "plants_seed"

# Flavor profiles for key vegetables
VEGETABLE_FLAVORS = {
    "tomato_cherry": {
        "flavor_profile_json": '["sweet", "tangy"]',
        "culinary_uses_json": '["fresh_eating", "sauce", "salsa", "roasting"]',
    },
    "tomato_beefsteak": {
        "flavor_profile_json": '["sweet", "mild"]',
        "culinary_uses_json": '["fresh_eating", "sauce", "roasting", "salsa"]',
    },
    "tomato_roma": {
        "flavor_profile_json": '["tangy", "umami"]',
        "culinary_uses_json": '["sauce", "salsa", "roasting", "canning"]',
    },
    "tomato_heirloom_black_krim": {
        "flavor_profile_json": '["smoky", "sweet", "earthy"]',
        "culinary_uses_json": '["fresh_eating", "sauce", "roasting", "salad"]',
    },
    "tomato_heirloom_brandwine": {
        "flavor_profile_json": '["sweet", "tangy", "rich"]',
        "culinary_uses_json": '["fresh_eating", "salad", "sandwich", "sauce"]',
    },
    "pepper_bell": {
        "flavor_profile_json": '["sweet", "crisp", "mild"]',
        "culinary_uses_json": '["fresh_eating", "roasting", "stuffed", "stir_fry", "salsa"]',
    },
    "pepper_jalapeno": {
        "flavor_profile_json": '["spicy", "earthy", "crisp"]',
        "culinary_uses_json": '["salsa", "pickling", "stuffed", "sauce", "fresh_eating"]',
    },
    "pepper_habanero": {
        "flavor_profile_json": '["spicy", "fruity", "floral"]',
        "culinary_uses_json": '["hot_sauce", "salsa", "pickling", "marinade"]',
    },
    "pepper_poblano": {
        "flavor_profile_json": '["earthy", "mild", "smoky"]',
        "culinary_uses_json": '["stuffed", "roasting", "sauce", "soup", "mole"]',
    },
    "pepper_anaheim": {
        "flavor_profile_json": '["mild", "earthy", "sweet"]',
        "culinary_uses_json": '["roasting", "stuffed", "salsa", "sauce", "chili_relleno"]',
    },
    "eggplant_black_beauty": {
        "flavor_profile_json": '["earthy", "mild", "umami"]',
        "culinary_uses_json": '["roasting", "grilling", "stew", "dip", "parmesan"]',
    },
    "zucchini": {
        "flavor_profile_json": '["mild", "crisp", "sweet"]',
        "culinary_uses_json": '["grilling", "roasting", "baking", "soup", "stir_fry", "bread"]',
    },
    "cucumber_slicing": {
        "flavor_profile_json": '["crisp", "mild", "fresh"]',
        "culinary_uses_json": '["fresh_eating", "salad", "pickling", "sandwich", "gazpacho"]',
    },
    "cucumber_pickling": {
        "flavor_profile_json": '["crisp", "tangy"]',
        "culinary_uses_json": '["pickling", "fresh_eating", "salad", "relish"]',
    },
    "carrot_nantes": {
        "flavor_profile_json": '["sweet", "crisp", "earthy"]',
        "culinary_uses_json": '["fresh_eating", "roasting", "soup", "juice", "cake", "stew"]',
    },
    "carrot_danvers": {
        "flavor_profile_json": '["sweet", "earthy", "crisp"]',
        "culinary_uses_json": '["fresh_eating", "roasting", "soup", "juice", "stew"]',
    },
    "beet_detroit": {
        "flavor_profile_json": '["earthy", "sweet"]',
        "culinary_uses_json": '["roasting", "salad", "soup", "pickling", "juice"]',
    },
    "radish_cherry_belle": {
        "flavor_profile_json": '["spicy", "crisp", "peppery"]',
        "culinary_uses_json": '["fresh_eating", "salad", "pickling", "garnish"]',
    },
    "lettuce_romaine": {
        "flavor_profile_json": '["crisp", "mild", "sweet"]',
        "culinary_uses_json": '["fresh_eating", "salad", "sandwich", "wrap", "caesar"]',
    },
    "lettuce_butterhead": {
        "flavor_profile_json": '["mild", "sweet", "buttery"]',
        "culinary_uses_json": '["fresh_eating", "salad", "sandwich", "wrap"]',
    },
    "spinach_bloomsdale": {
        "flavor_profile_json": '["earthy", "mild", "sweet"]',
        "culinary_uses_json": '["fresh_eating", "salad", "soup", "saute", "smoothie", "quiche"]',
    },
    "kale_lacinato": {
        "flavor_profile_json": '["earthy", "sweet", "nutty"]',
        "culinary_uses_json": '["saute", "soup", "salad", "chips", "smoothie", "stew"]',
    },
    "kale_curly": {
        "flavor_profile_json": '["earthy", "bitter", "peppery"]',
        "culinary_uses_json": '["saute", "soup", "salad", "chips", "smoothie", "stew"]',
    },
    "swiss_chard_rainbow": {
        "flavor_profile_json": '["earthy", "mild", "sweet"]',
        "culinary_uses_json": '["saute", "soup", "salad", "quiche", "stew", "wrap"]',
    },
    "broccoli_calabrese": {
        "flavor_profile_json": '["earthy", "sweet", "nutty"]',
        "culinary_uses_json": '["steaming", "roasting", "stir_fry", "soup", "salad", "casserole"]',
    },
    "cauliflower_snowball": {
        "flavor_profile_json": '["mild", "nutty", "sweet"]',
        "culinary_uses_json": '["roasting", "steaming", "rice", "soup", "curry", "casserole"]',
    },
    "cabbage_green": {
        "flavor_profile_json": '["mild", "sweet", "peppery"]',
        "culinary_uses_json": '["slaw", "soup", "stir_fry", "fermenting", "roasting", "stuffed"]',
    },
    "cabbage_red": {
        "flavor_profile_json": '["earthy", "sweet", "peppery"]',
        "culinary_uses_json": '["slaw", "braising", "fermenting", "soup", "salad", "pickling"]',
    },
    "onion_yellow": {
        "flavor_profile_json": '["sweet", "umami", "pungent"]',
        "culinary_uses_json": '["saute", "soup", "stew", "caramelized", "roasting", "base"]',
    },
    "onion_red": {
        "flavor_profile_json": '["sweet", "mild", "pungent"]',
        "culinary_uses_json": '["fresh_eating", "salad", "pickling", "grilling", "salsa", "sandwich"]',
    },
    "garlic_softneck": {
        "flavor_profile_json": '["pungent", "umami", "spicy"]',
        "culinary_uses_json": '["saute", "roasting", "sauce", "marinade", "base", "aioli"]',
    },
    "garlic_hardneck": {
        "flavor_profile_json": '["pungent", "spicy", "complex"]',
        "culinary_uses_json": '["roasting", "saute", "sauce", "marinade", "pesto", "base"]',
    },
    "potato_russet": {
        "flavor_profile_json": '["earthy", "mild", "starchy"]',
        "culinary_uses_json": '["baking", "frying", "mashing", "roasting", "soup", "gratin"]',
    },
    "potato_yukon_gold": {
        "flavor_profile_json": '["buttery", "creamy", "earthy"]',
        "culinary_uses_json": '["mashing", "roasting", "boiling", "salad", "gratin", "soup"]',
    },
    "potato_red": {
        "flavor_profile_json": '["creamy", "sweet", "waxy"]',
        "culinary_uses_json": '["boiling", "roasting", "salad", "soup", "hash", "gratin"]',
    },
    "sweet_potato_beauregard": {
        "flavor_profile_json": '["sweet", "earthy", "creamy"]',
        "culinary_uses_json": '["roasting", "baking", "mashing", "pie", "fries", "soup", "casserole"]',
    },
    "corn_sweet": {
        "flavor_profile_json": '["sweet", "crisp", "milky"]',
        "culinary_uses_json": '["grilling", "boiling", "roasting", "salad", "chowder", "fritters", "creamed"]',
    },
    "pea_snap": {
        "flavor_profile_json": '["sweet", "crisp", "fresh"]',
        "culinary_uses_json": '["fresh_eating", "salad", "stir_fry", "steaming", "soup", "saute"]',
    },
    "pea_snow": {
        "flavor_profile_json": '["sweet", "crisp", "mild"]',
        "culinary_uses_json": '["stir_fry", "salad", "steaming", "fresh_eating", "saute"]',
    },
    "green_bean_bush": {
        "flavor_profile_json": '["crisp", "sweet", "fresh"]',
        "culinary_uses_json": '["steaming", "saute", "roasting", "casserole", "salad", "pickling"]',
    },
    "green_bean_pole": {
        "flavor_profile_json": '["crisp", "sweet", "fresh"]',
        "culinary_uses_json": '["steaming", "saute", "roasting", "casserole", "salad", "pickling"]',
    },
    "pumpkin_sugar_pie": {
        "flavor_profile_json": '["sweet", "earthy", "creamy"]',
        "culinary_uses_json": '["pie", "roasting", "soup", "puree", "bread", "muffin", "casserole"]',
    },
    "pumpkin_jack_o_lantern": {
        "flavor_profile_json": '["mild", "earthy", "stringy"]',
        "culinary_uses_json": '["carving", "roasting_seeds", "soup", "puree", "bread"]',
    },
    "winter_squash_butternut": {
        "flavor_profile_json": '["sweet", "nutty", "creamy"]',
        "culinary_uses_json": '["roasting", "soup", "puree", "risotto", "pie", "ravioli", "casserole"]',
    },
    "winter_squash_acorn": {
        "flavor_profile_json": '["sweet", "nutty", "earthy"]',
        "culinary_uses_json": '["roasting", "stuffed", "soup", "puree", "salad", "casserole"]',
    },
    "winter_squash_spaghetti": {
        "flavor_profile_json": '["mild", "sweet", "stringy"]',
        "culinary_uses_json": '["roasting", "pasta_substitute", "sauce", "casserole", "salad"]',
    },
}

# Flavor profiles for key fruits
FRUIT_FLAVORS = {
    "strawberry_june_bearing": {
        "flavor_profile_json": '["sweet", "tangy", "floral"]',
        "culinary_uses_json": '["fresh_eating", "jam", "dessert", "salad", "smoothie", "pie", "shortcake"]',
    },
    "strawberry_everbearing": {
        "flavor_profile_json": '["sweet", "tangy", "floral"]',
        "culinary_uses_json": '["fresh_eating", "jam", "dessert", "salad", "smoothie", "pie"]',
    },
    "blueberry_highbush": {
        "flavor_profile_json": '["sweet", "tangy", "floral"]',
        "culinary_uses_json": '["fresh_eating", "jam", "muffin", "pancake", "pie", "smoothie", "salad"]',
    },
    "raspberry_red": {
        "flavor_profile_json": '["sweet", "tangy", "floral"]',
        "culinary_uses_json": '["fresh_eating", "jam", "dessert", "sauce", "smoothie", "salad"]',
    },
    "blackberry_thornless": {
        "flavor_profile_json": '["sweet", "earthy", "tangy"]',
        "culinary_uses_json": '["fresh_eating", "jam", "cobbler", "pie", "wine", "smoothie", "salad"]',
    },
    "apple_gala": {
        "flavor_profile_json": '["sweet", "crisp", "mild"]',
        "culinary_uses_json": '["fresh_eating", "pie", "sauce", "salad", "cider", "baking"]',
    },
    "apple_fuji": {
        "flavor_profile_json": '["sweet", "crisp", "juicy"]',
        "culinary_uses_json": '["fresh_eating", "pie", "sauce", "salad", "cider", "baking"]',
    },
    "apple_granny_smith": {
        "flavor_profile_json": '["tangy", "crisp", "tart"]',
        "culinary_uses_json": '["pie", "sauce", "baking", "salad", "cider", "caramel_apple"]',
    },
    "apple_honeycrisp": {
        "flavor_profile_json": '["sweet", "tangy", "crisp", "juicy"]',
        "culinary_uses_json": '["fresh_eating", "pie", "salad", "sauce", "cider", "baking"]',
    },
    "peach_elberta": {
        "flavor_profile_json": '["sweet", "floral", "juicy"]',
        "culinary_uses_json": '["fresh_eating", "pie", "cobbler", "jam", "grilling", "salad", "smoothie"]',
    },
    "plum_santa_rosa": {
        "flavor_profile_json": '["sweet", "tangy", "juicy"]',
        "culinary_uses_json": '["fresh_eating", "jam", "pie", "sauce", "grilling", "chutney"]',
    },
    "cherry_bing": {
        "flavor_profile_json": '["sweet", "rich", "juicy"]',
        "culinary_uses_json": '["fresh_eating", "pie", "jam", "dessert", "clafoutis", "sauce"]',
    },
    "cherry_montmorency": {
        "flavor_profile_json": '["tangy", "tart", "bright"]',
        "culinary_uses_json": '["pie", "jam", "juice", "sauce", "dessert", "dried"]',
    },
    "grape_concord": {
        "flavor_profile_json": '["sweet", "tangy", "foxy", "floral"]',
        "culinary_uses_json": '["juice", "jelly", "wine", "fresh_eating", "pie", "jam"]',
    },
    "grape_thompson_seedless": {
        "flavor_profile_json": '["sweet", "mild", "crisp"]',
        "culinary_uses_json": '["fresh_eating", "raisin", "salad", "juice", "dessert"]',
    },
    "melon_cantaloupe": {
        "flavor_profile_json": '["sweet", "floral", "musky"]',
        "culinary_uses_json": '["fresh_eating", "salad", "smoothie", "sorbet", "prosciutto_wrap"]',
    },
    "melon_honeydew": {
        "flavor_profile_json": '["sweet", "mild", "floral"]',
        "culinary_uses_json": '["fresh_eating", "salad", "smoothie", "sorbet", "soup"]',
    },
    "watermelon_sugar_baby": {
        "flavor_profile_json": '["sweet", "crisp", "juicy"]',
        "culinary_uses_json": '["fresh_eating", "salad", "juice", "sorbet", "gazpacho", "pickled_rind"]',
    },
    "fig_brown_turkey": {
        "flavor_profile_json": '["sweet", "honey", "jammy"]',
        "culinary_uses_json": '["fresh_eating", "jam", "dessert", "salad", "cheese_pairing", "grilling", "baking"]',
    },
}

# Flavor profiles for key herbs
HERB_FLAVORS = {
    "basil_genovese": {
        "flavor_profile_json": '["herbaceous", "sweet", "spicy", "clove"]',
        "culinary_uses_json": '["fresh_eating", "pesto", "sauce", "salad", "pizza", "pasta", "soup"]',
    },
    "basil_thai": {
        "flavor_profile_json": '["herbaceous", "spicy", "anise", "licorice"]',
        "culinary_uses_json": '["curry", "stir_fry", "soup", "noodle", "salad", "fresh_eating"]',
    },
    "oregano_greek": {
        "flavor_profile_json": '["earthy", "pungent", "peppery", "bitter"]',
        "culinary_uses_json": '["sauce", "pizza", "marinade", "roasting", "greek", "salad", "soup"]',
    },
    "oregano_mexican": {
        "flavor_profile_json": '["earthy", "citrusy", "minty", "less_pungent"]',
        "culinary_uses_json": '["mexican", "salsa", "beans", "soup", "marinade", "taco"]',
    },
    "thyme_english": {
        "flavor_profile_json": '["earthy", "herbaceous", "minty", "lemony"]',
        "culinary_uses_json": '["roasting", "soup", "stew", "marinade", "stuffing", "sauce", "bread"]',
    },
    "thyme_lemon": {
        "flavor_profile_json": '["citrusy", "herbaceous", "floral"]',
        "culinary_uses_json": '["fish", "chicken", "salad", "marinade", "tea", "dessert", "sauce"]',
    },
    "rosemary_arrecht": {
        "flavor_profile_json": '["piney", "earthy", "woody", "citrusy"]',
        "culinary_uses_json": '["roasting", "potato", "bread", "marinade", "soup", "focaccia", "lamb"]',
    },
    "sage_common": {
        "flavor_profile_json": '["earthy", "peppery", "minty", "savory"]',
        "culinary_uses_json": '["stuffing", "roasting", "pasta", "sausage", "butter", "soup", "tea"]',
    },
    "mint_spearmint": {
        "flavor_profile_json": '["minty", "sweet", "cool", "herbaceous"]',
        "culinary_uses_json": '["tea", "dessert", "salad", "sauce", "cocktail", "middle_eastern", "lamb"]',
    },
    "mint_peppermint": {
        "flavor_profile_json": '["minty", "cool", "menthol", "strong"]',
        "culinary_uses_json": '["tea", "dessert", "chocolate", "cocktail", "sauce", "middle_eastern"]',
    },
    "cilantro_santo": {
        "flavor_profile_json": '["citrusy", "herbaceous", "soapy", "bright"]',
        "culinary_uses_json": '["salsa", "guacamole", "curry", "soup", "salad", "taco", "marinade"]',
    },
    "dill_bouquet": {
        "flavor_profile_json": '["herbaceous", "tangy", "anise", "grassy"]',
        "culinary_uses_json": '["pickling", "fish", "potato", "salad", "sauce", "soup", "bread"]',
    },
    "parsley_flat_leaf": {
        "flavor_profile_json": '["herbaceous", "peppery", "clean", "fresh"]',
        "culinary_uses_json": '["garnish", "salad", "sauce", "soup", "pesto", "tabbouleh", "marinade"]',
    },
    "parsley_curly": {
        "flavor_profile_json": '["herbaceous", "mild", "grassy"]',
        "culinary_uses_json": '["garnish", "salad", "soup", "sauce", "tabbouleh"]',
    },
    "chives_common": {
        "flavor_profile_json": '["onion", "mild", "fresh", "grassy"]',
        "culinary_uses_json": '["garnish", "salad", "soup", "egg", "potato", "sauce", "compound_butter"]',
    },
    "tarragon_french": {
        "flavor_profile_json": '["anise", "licorice", "sweet", "herbaceous"]',
        "culinary_uses_json": '["sauce", "chicken", "fish", "egg", "salad", "vinegar", "bearnaise"]',
    },
    "lavender_english": {
        "flavor_profile_json": '["floral", "sweet", "herbaceous", "citrusy"]',
        "culinary_uses_json": '["tea", "dessert", "honey", "shortbread", "syrup", "cocktail", "herbes_de_provence"]',
    },
}


def add_flavor_to_file(filename: str, flavor_map: dict):
    """Add flavor profiles to a catalog JSON file."""
    filepath = CATALOG_DIR / filename
    with filepath.open("r", encoding="utf-8") as f:
        data = json.load(f)
    
    modified = 0
    for entry in data:
        key = entry.get("key")
        if key in flavor_map:
            entry.update(flavor_map[key])
            modified += 1
    
    with filepath.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    
    print(f"Updated {modified} entries in {filename}")


def main():
    add_flavor_to_file("vegetable.json", VEGETABLE_FLAVORS)
    add_flavor_to_file("fruit.json", FRUIT_FLAVORS)
    add_flavor_to_file("herb.json", HERB_FLAVORS)
    print("Done adding flavor profiles!")


if __name__ == "__main__":
    main()