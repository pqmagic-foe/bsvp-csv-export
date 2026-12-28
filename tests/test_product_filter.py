# -*- coding: utf-8 -*-
"""Aufruf im Hauptverzeichnis (benötigt den Ordner configs): python -m unittest discover tests"""
import os
import tempfile
import unittest

from modules.exporter.product_filter import ProductFilters, clean, length, number
from modules.exporter.shop_techdata import ShopTechdataExporter
from modules.logger import Logger


def product(article_number="X1", **techdata):
    return {"ARTNR": article_number, "NAME": "Test", "PRICE": "3710",
            "TECHDATA": {"0000" + key[1:]: value for key, value in techdata.items()}}


class ProductFilterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.filters = ProductFilters("configs/")

    def filter_of(self, *args, **techdata):
        return self.filters.values(product(*args, **techdata))[0]

    def test_values(self):
        self.assertEqual(number("+2°C"), "2")
        self.assertEqual(number("-18"), "-18")
        self.assertEqual(number("-0"), "0")
        self.assertEqual(number("1344 mm"), "1344")
        self.assertIsNone(number("260/540"))
        self.assertEqual(length("650 + 770"), 1420)
        self.assertEqual(length("2 x 890"), 1780)
        self.assertIsNone(length("ca. 5"))
        self.assertEqual(clean("a\u00a0 b\n§c"), "a b c")

    def test_assignment(self):
        self.assertEqual(self.filter_of(_191="Kühlschrank"), "Kühlschrank")
        self.assertEqual(self.filter_of(_191="Ausgabestrecken"), "Salatbar")
        self.assertEqual(self.filter_of(_191="Kühltische"), "Kühltisch")
        self.assertEqual(self.filter_of("KBS-303014", _191="Kühltische"), "")
        self.assertEqual(self.filter_of(_191="Belegstation"), "Kühltisch")
        self.assertEqual(self.filter_of(_191="Tiefkühlregal"), "Kühlregal")
        self.assertEqual(self.filter_of(_191="Eis- und Wasserdispenser"), "Eisbereiter")
        self.assertEqual(self.filter_of(_191="Kühlzelle", _246="Kühlzelle"), "Kühlzelle")
        self.assertEqual(self.filter_of(_191="Kühlzelle", _246="Regalsystem"), "Kühlzellenregal")
        for product_type in ("Kühlvitrine", "Panoramavitrine"):
            self.assertEqual(self.filter_of(_191=product_type, _246="Panoramakühlvitrine"), "Panoramavitrine")
        for purpose in ("Sushivitrine", "Aufsatzkühlvitrine Sushi ", "Tapaskühler"):
            self.assertEqual(self.filter_of(_191="Kühlvitrine", _246=purpose), "Tapas- und Sushikühler")
        self.assertEqual(self.filter_of(_191="Kühlvitrine", _246="Kuchenvitrine"), "Kühlvitrine")
        self.assertEqual(self.filter_of("Tefc-54811"), "Schockfroster")
        self.assertEqual(self.filter_of("LF-3185247"), "Gitterrost")
        self.assertEqual(self.filter_of(), "")

    def test_unknown_product_type_is_reported(self):
        self.assertEqual(self.filters.values(product(_191="Rahmenheizungen"))[3], [])
        self.assertIn("Toaster", self.filters.values(product(_191="Toaster"))[3][0])

    def test_nothing_is_lost_or_doubled(self):
        name, values, remaining, hints = self.filters.values(product(
            _191="Kühlwanne", _058="1122 mm", _059="260/540", _189="Sondermaß",
            _145="Ventiliert", _226="+4", _225="+10", _139="R 290a (Propan) / 3 oder R454C / 148",
            _110="24 Monate", _154="$LP$", _152="keine Angabe"))
        self.assertEqual(name, "Kühlwanne")
        self.assertEqual(values, {"breite": "1122", "kuehlart": "Umluft", "temperaturbereich": "4|10",
                                  "kaeltemittel": "R 290 oder R 454C"})
        self.assertEqual(remaining["0000059"], "260/540")
        self.assertEqual(remaining["0000189"], "Sondermaß")
        self.assertEqual(remaining["0000110"], "24 Monate")
        self.assertEqual(remaining["0000154"], "3710")
        self.assertNotIn("0000152", remaining)
        self.assertNotIn("0000058", remaining)
        self.assertEqual(len(hints), 2)  # Höhe und Norm

    def test_two_temperature_zones(self):
        def temperature(lowest, highest):
            return self.filters.values(product(_191="Kühltruhe", _226=lowest, _225=highest))
        for lowest, highest, expected in (
                ("-24 / -1", "-18 / +8", "-24|8"),
                ("+3 (+) / -18 (-) / 0 (S)", "+15 (+) / -23 (-) / +2 (S)", "-23|15"),
                ("-24 bis -18", "\u22121 bis +8", "-24|8"),
                ("-21", "-18 /+ 1", "-21|1"),
                ("+1°C / -14°C", "+15°C / -28°C", "-28|15")):
            self.assertEqual(temperature(lowest, highest)[1]["temperaturbereich"], expected)
        # der Wortlaut bleibt erhalten
        self.assertIn("-24 / -1", temperature("-24 / -1", "-18 / +8")[2].values())
        self.assertNotIn("temperaturbereich", temperature("+5°C voreingestellt", "+5°C")[1])

    def test_incomplete_temperature_stays(self):
        _, values, remaining, hints = self.filters.values(product(_191="Kühlschrank", _226="+2"))
        self.assertNotIn("temperaturbereich", values)
        self.assertEqual(remaining["0000226"], "+2")
        self.assertEqual(len(hints), 1)

    def test_longest_side(self):
        values = self.filters.values(product(_191="Kühlzelle", _246="Regalsystem", _394="650 + 770", _395="940"))[1]
        self.assertEqual(values["breite_laengster_schenkel"], "1420")


class DuplicateArticlesTest(unittest.TestCase):
    def test_eureka_leaves_out_tefcold_articles(self):
        with tempfile.TemporaryDirectory() as directory:
            def write(name, article_number, flag="export"):
                path = os.path.join(directory, name)
                with open(path, "w", encoding="utf-8") as file:
                    file.write("ARTNR={}§+§NAME=N§+§EXPORTFLAG={}".format(article_number, flag))
                return path
            Logger().logger.log_path = os.path.join(directory, "log")
            exporter = ShopTechdataExporter({
                "Tefcold": {"products": {"a": write("a", "1"), "b": write("b", "2", "no")}},
                "eureka 2021": {"products": {"a": write("c", "1"), "b": write("d", "2"), "c": write("e", "3")}}
            })
            exporter._ShopTechdataExporter__prepare_manufacturer("eureka 2021")
            # "2" wird bei Tefcold nicht exportiert und muss deshalb bei eureka bleiben
            self.assertEqual(exporter.excluded_articles, {"1"})
            exporter._ShopTechdataExporter__prepare_manufacturer("Tefcold")
            self.assertEqual(exporter.excluded_articles, set())


if __name__ == "__main__":
    unittest.main()
