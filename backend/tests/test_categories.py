import unittest

from api.categories import category_group


class CategoryTests(unittest.TestCase):
    def test_retailer_departments_and_mixed_titles(self):
        cases = [
            ('fruit_juice', 'Apple Juice', 'Beverages'),
            ('dry-fruits-aesc-dryfruits2', 'Salted Almonds', 'Staples'),
            ('Dairy & Beverages', 'Apple Juice', 'Beverages'),
            ('Dairy & Beverages', 'Amul Butter', 'Dairy, Bread & Eggs'),
            ('cutting_chopping', 'Vegetable & Fruit Chopper', 'Household'),
            ('hair_care', 'Coconut Oil', 'Personal Care'),
            ('Chips_Crisps', 'Cheese & Herbs Corn Chips', 'Snacks'),
            ('eggs-meat-fish', 'Free Range Eggs', 'Dairy, Bread & Eggs'),
            ('eggs-meat-fish', 'Boneless Chicken', 'Meat & Seafood'),
            ('Grocery', 'Tomato Ketchup', 'Pantry & Condiments'),
            (None, 'Stainless Steel Glass Set', 'Household'),
            ('Unknown', 'Cotton Steam Mask', 'Other'),
        ]
        for department, title, category in cases:
            with self.subTest(department=department, title=title):
                self.assertEqual(category_group(department, title), category)
