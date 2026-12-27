"""Run with: python3 -m unittest discover scripts"""
import collections
import unittest

from tidy import tidy, tidy_name


def row(code, name, brand="Tesco", quantity=None, kcal=100, protein=5, carbs=10, sugars=2, fat=3, saturates=1, fibre=1, salt=.1, flags=0, popularity=0):
    return [code, name, brand, quantity, None, 0, kcal, protein, carbs, sugars, fat, saturates, fibre, salt, flags, None, popularity]


class Tidy(unittest.TestCase):
    def name(self, text, brand="Tesco", quantity=None):
        return tidy_name(text, brand, quantity, collections.Counter())

    def test_names(self):
        self.assertEqual(self.name("LEMON LAYERED SLICES"), "Lemon layered slices")
        self.assertEqual(self.name("BBQ CHICKEN 2X"), "BBQ chicken 2X")
        self.assertEqual(self.name("TUC"), "TUC")
        self.assertEqual(self.name("098381 Pringles Paprika"), "Pringles Paprika")
        self.assertEqual(self.name("Tesco Tesco Houmous"), "Tesco Houmous")
        self.assertEqual(self.name("Pot noodles £1.29"), "Pot noodles")
        self.assertEqual(self.name("Puur melk wit nutri-score"), "Puur melk wit")
        self.assertEqual(self.name("Fish Fingers", "Iceland"), "Fish Fingers")

    def test_pack_size_only_goes_when_it_is_shown_beside_the_name(self):
        self.assertEqual(self.name("Orange Marmalade 340G", quantity="340 g"), "Orange Marmalade")
        self.assertEqual(self.name("Orange Marmalade 340G"), "Orange Marmalade 340G")
        self.assertEqual(self.name("Crisps 6 x 25g", quantity="25 g"), "Crisps 6 x 25g")
        self.assertEqual(self.name("Protein bar 20g", quantity="60 g"), "Protein bar 20g")

    def test_same_product_shows_once_and_keeps_every_barcode(self):
        rows = [row(1, "Houmous", popularity=5), row(2, "TESCO HOUMOUS", popularity=9), row(3, "Houmous", kcal=101), row(4, "Houmous", brand=None)]
        shown, _ = tidy(rows, {})
        self.assertEqual(shown, {1: 2, 2: 2, 3: 3, 4: 4})

    def test_other_or_unknown_allergens_are_never_merged(self):
        rows = [row(1, "Houmous"), row(2, "Houmous"), row(3, "Houmous")]
        shown, _ = tidy(rows, {1: ["en:sesame-seeds"], 2: ["en:sesame-seeds", "en:milk"], 3: None})
        self.assertEqual(shown, {1: 1, 2: 2, 3: 3})

    def test_impossible_figures_leave_search_but_keep_their_values(self):
        rows = [row(1, "Oats", protein=33, carbs=60, fat=19), row(2, "Sauce", saturates=3.7, fat=3)]
        shown, _ = tidy(rows, {})
        self.assertEqual(shown, {1: None, 2: 2})
        self.assertEqual(rows[0][7:9], [33, 60])

    def test_brands_get_one_spelling(self):
        rows = [row(1, "A", "HP"), row(2, "B", "HP"), row(3, "C", "Hp"), row(4, "D", "JUMBO"), row(5, "E", "JUMBO"), row(6, "F", "Jumbo")]
        tidy(rows, {})
        self.assertEqual([r[2] for r in rows], ["HP"] * 3 + ["Jumbo"] * 3)


if __name__ == "__main__":
    unittest.main()
