# -*- coding: utf-8 -*-
"""Shop + JSON-LD, erweitert um den Produktfilter und alle technischen Daten.

Aufbau einer Zeile:
  1. alle Spalten von "Shop + JSON-LD", unverändert
  2. cfg_typ (Filter des Artikels) und je Filterfeld eine Spalte cfg_<Feldname>,
     bei jedem Hersteller dieselben Spalten in derselben Reihenfolge
  3. je übrigem Merkmal eine Spalte "td_<Feldnummer> <Bezeichnung>", nur Merkmale,
     die beim Hersteller mindestens einmal gefüllt sind
"""
from modules.constants import ARTICLE_NUMBER, SHOP_TECHDATA_NAME
from modules.exporter.product_filter import ProductFilters, clean
from modules.exporter.shop_jsonld import ShopJsonLDExporter
from modules.logger import Logger
from modules.parser.attributes import parse_attributes
from modules.parser.prod import parse_product

EXPORTABLE_FLAGS = ["export", "explicit"]


def is_exportable(prod_fields):
    return prod_fields.get("EXPORTFLAG", "export") in EXPORTABLE_FLAGS


class ShopTechdataExporter(ShopJsonLDExporter):

    def __init__(self, manufacturers):
        super().__init__(manufacturers)
        self.filters = None
        self.setup_error = None
        self.__reset()
        # Ein Fehler in den Definitionen darf nur diesen Export verhindern
        try:
            self.filters = ProductFilters(self.configs_base_directory)
            self.attribute_labels = parse_attributes()
        except Exception as error:
            self.setup_error = "KONFIGURATION TECHNISCHE DATEN: {}".format(error)
            print(self.setup_error, flush=True)

    def __reset(self):
        self.current_manufacturer = None
        self.techdata_columns = []
        self.excluded_articles = set()

    def name(self):
        return SHOP_TECHDATA_NAME

    def setup(self):
        super().setup()
        self.__reset()

    def __products(self, manufacturer_name):
        for product_path in self.manufacturers[manufacturer_name]["products"].values():
            try:
                fields, attribute_names, _, error_code = parse_product(product_path)
            except OSError:
                continue
            if error_code is None and is_exportable(fields):
                yield fields, attribute_names

    def __prepare_manufacturer(self, manufacturer_name):
        # Die Kopfzeile steht vor dem ersten Artikel fest, deshalb vorab alle lesen
        preferred = self.filters.rules.get("doppelte_artikel", {}).get(manufacturer_name)
        self.excluded_articles = set()
        if preferred in self.manufacturers:
            self.excluded_articles = set(
                fields.get(ARTICLE_NUMBER) for fields, _ in self.__products(preferred))

        labels = {}
        for fields, attribute_names in self.__products(manufacturer_name):
            if fields.get(ARTICLE_NUMBER) in self.excluded_articles:
                continue
            for field_id in self.filters.values(fields)[2]:
                if field_id not in labels:
                    labels[field_id] = self.attribute_labels.get(field_id) or attribute_names.get(field_id, "")
        self.techdata_columns = [
            (field_id, "td_{} {}".format(field_id, clean(labels[field_id])).strip())
            for field_id in sorted(labels)
        ]
        self.current_manufacturer = manufacturer_name

    def header_fields(self, prod_fields, ilugg_fields):
        return super().header_fields(prod_fields, ilugg_fields) \
            + ["cfg_typ"] \
            + ["cfg_" + name for name in self.filters.columns] \
            + [column for _, column in self.techdata_columns]

    def write_to_csv(self, parameters):
        if self.setup_error is not None:
            return self.setup_error
        if self.current_manufacturer != parameters["manufacturer_name"]:
            self.__prepare_manufacturer(parameters["manufacturer_name"])
        article_number = parameters["fields"].get(ARTICLE_NUMBER)
        if article_number in self.excluded_articles:
            Logger().log("{}: ausgelassen, wird bereits mit einem anderen Hersteller exportiert".format(article_number))
            return None
        return super().write_to_csv(parameters)

    def extract_information(self, prod_fields, ilugg_fields, attribute_names, attribute_types):
        row = super().extract_information(prod_fields, ilugg_fields, attribute_names, attribute_types)
        filter_name, filter_values, remaining, hints = self.filters.values(prod_fields)
        for hint in hints:
            Logger().log("[TECHDATEN] {}: {}".format(prod_fields.get(ARTICLE_NUMBER), hint))
        row.append(filter_name)
        row += [filter_values.get(name, "") for name in self.filters.columns]
        row += [remaining.get(field_id, "") for field_id, _ in self.techdata_columns]
        return row
