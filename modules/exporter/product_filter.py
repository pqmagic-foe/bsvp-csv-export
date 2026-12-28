# -*- coding: utf-8 -*-
"""Ordnet Artikel den Produktfiltern des Shops zu und bereitet ihre technischen Daten auf.

Die Definition eines Filters ist eine JSON-Datei im Ordner 'Konfigurator'. Eine
Datei gleichen Namens im Ordner 'Produktfilter' hat Vorrang; dort liegen auch die
Filter, die der bisherige Konfigurator-Export nicht kennt.
"""
import copy
import json
import os
import re
from collections import OrderedDict

from modules.constants import ARTICLE_NUMBER, CONFIGURATOR_NAME, MASK, PRODUCT_TYPE_ID, TECHDATA
from modules.exporter.utils.unescape_bsvp import unescape_bsvp_to_text
from modules.formatter import format_options_jsonld, formatters

RULES_FILE = "Technische Daten.json"
FILTER_DIRECTORY = "Produktfilter"
TEMPERATURE_FROM = "0000226"
TEMPERATURE_TO = "0000225"
TEMPERATURE_FIELD = "temperaturbereich"


def clean(value):
    """Text ohne BSVP-Codes, Zeilenumbrüche, Trennzeichen und doppelte Leerzeichen."""
    if value is None:
        return ""
    value = unescape_bsvp_to_text(str(value)).replace("§", " ")
    return re.sub(r"\s+", " ", value).strip()


def field_name(name):
    """Feldname so, wie ihn der Import im Shop bildet."""
    for character, substitute in {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "ae", "Ö": "oe",
                                  "Ü": "ue", "ß": "ss", " ": "_", "-": "_"}.items():
        name = name.replace(character, substitute)
    return name.lower()


def number(value):
    """'1344 mm' -> '1344', '+2°C' -> '2'; None, wenn es keine einzelne Zahl ist."""
    match = re.match(r"^([+-]?)\s*(\d+(?:[.,]\d+)?)\s*(?:mm|cm|l|Liter|°\s*C|°)?$", value, re.IGNORECASE)
    if match is None:
        return None
    digits = match.group(2)
    return "-" + digits if match.group(1) == "-" and float(digits.replace(",", ".")) != 0 else digits


def zone_temperatures(value):
    """'-24 / -1' -> ['-24', '-1'], '+3 (+) / -18 (-)' -> ['3', '-18']; None, wenn etwas anderes darin steht."""
    value = value.replace("\u2212", "-")
    value = re.sub(r"\((?:[+-]|S)\)", "", value, flags=re.IGNORECASE)
    value = re.sub(r"([+-])\s+(?=\d)", r"\1", value)
    temperatures = [number(part.strip()) for part in re.split(r"/|\bbis\b", value)]
    if None in temperatures:
        return None
    return [t.replace(",", ".") for t in temperatures]


def length(value):
    """Länge in mm; rechnet '650 + 770' und '2 x 890' aus."""
    total = 0
    for part in re.sub(r"\s*mm\b", "", value, flags=re.IGNORECASE).split("+"):
        match = re.match(r"^\s*(?:(\d+)\s*[x×]\s*)?(\d+)\s*$", part, re.IGNORECASE)
        if match is None:
            return None
        total += int(match.group(1) or 1) * int(match.group(2))
    return total


class ProductFilters:
    def __init__(self, configs_directory):
        with open(configs_directory + RULES_FILE, "r", encoding="utf-8") as rules_file:
            self.rules = json.load(rules_file)
        self.empty_values = set([""] + [clean(v).lower() for v in self.rules.get("leere_werte", [])])

        self.filters = OrderedDict()
        for directory in [CONFIGURATOR_NAME, FILTER_DIRECTORY]:
            self.__load_filters(configs_directory + directory + "/")
        self.filters = OrderedDict(sorted(self.filters.items()))

        self.product_types = self.__map_product_types()
        self.without_filter = set(clean(t).lower() for t in self.rules.get("ohne_filter", []))
        self.general_rules = self.__general_rules()
        self.columns = []
        for definition in self.filters.values():
            for name in definition["columns"]:
                if name not in self.columns:
                    self.columns.append(name)

    def __load_filters(self, directory):
        for file_name in os.listdir(directory):
            if not file_name.endswith(".json"):
                continue
            with open(directory + file_name, "r", encoding="utf-8") as filter_file:
                config = json.load(filter_file, object_pairs_hook=OrderedDict)
            fields = OrderedDict()
            has_temperature = False
            for field_id, name in config["felder"].items():
                if field_id in (TEMPERATURE_FROM, TEMPERATURE_TO):
                    has_temperature = True
                elif re.match(r"^\d+$", field_id):
                    fields[field_id] = field_name(name)
            has_temperature = has_temperature or TEMPERATURE_FIELD in config.get("kombinationen", {})
            largest = config.get("groesster_wert", {})
            self.filters[file_name[:-len(".json")]] = {
                "product_type": clean(config["produkttyp"]),
                "fields": fields,
                "temperature": has_temperature,
                "largest": largest,
                "numbers": config.get("zahlen", []),
                "allowed": config.get("erlaubt", {}),
                "replacements": config.get("formatierungen", {}).get("ersetzungen", []),
                "columns": list(fields.values()) + list(largest.keys())
                    + ([TEMPERATURE_FIELD] if has_temperature else [])
            }

    def __map_product_types(self):
        # Ein Produkttyp, den mehrere Filter nennen, muss in der Regeldatei stehen
        assigned = {clean(k).lower(): v for k, v in self.rules.get("produkttypen", {}).items()}
        targets = list(assigned.values()) + [r["filter"] for r in self.rules.get("regeln", [])] \
            + [f for f in self.rules.get("artikel", {}).values() if f]
        for target in targets:
            if target not in self.filters:
                raise ValueError("'{}' nennt den unbekannten Filter '{}'".format(RULES_FILE, target))
        by_rule = set(rule["filter"] for rule in self.rules.get("regeln", []))
        for name, definition in self.filters.items():
            product_type = definition["product_type"].lower()
            if name in by_rule or name in assigned.values() and product_type in assigned:
                continue
            if product_type in assigned and assigned[product_type] != name:
                raise ValueError("Der Produkttyp '{}' gehört zu mehreren Filtern: '{}' und '{}'".format(
                    definition["product_type"], assigned[product_type], name))
            assigned[product_type] = name
        return assigned

    def __general_rules(self):
        # Kopie, damit die Regeln der übrigen Exporte unverändert bleiben
        rules = copy.deepcopy(format_options_jsonld)
        for options in rules.values():
            for option in options:
                if "before" in option:
                    option["before"] = [clean(v) for v in option["before"]]
        return rules

    def is_empty(self, value):
        return value.lower() in self.empty_values

    def techdata(self, prod_fields):
        techdata = prod_fields.get(TECHDATA)
        if not isinstance(techdata, dict):
            return {}
        values = {}
        for field_id, value in techdata.items():
            # BSVP speichert Listenpreis und Artikelnummer nur als Platzhalter
            value = value.replace("$LP$", prod_fields.get("PRICE", ""))
            value = value.replace("$Artikelnumber$", prod_fields.get(ARTICLE_NUMBER, ""))
            values[field_id] = clean(value)
        return values

    def assign(self, prod_fields, techdata):
        """Liefert (Name des Filters oder "", Hinweis oder None)."""
        article_number = prod_fields.get(ARTICLE_NUMBER, "")
        if article_number in self.rules.get("artikel", {}):
            return self.rules["artikel"][article_number], None
        product_type = techdata.get(PRODUCT_TYPE_ID, "")
        if self.is_empty(product_type):
            return "", None
        for rule in self.rules.get("regeln", []):
            if product_type.lower() in [t.lower() for t in rule["produkttypen"]] \
                    and techdata.get(rule["feld"], "").lower() in [v.lower() for v in rule["werte"]]:
                return rule["filter"], None
        if product_type.lower() in self.product_types:
            return self.product_types[product_type.lower()], None
        if product_type.lower() in self.without_filter:
            return "", None
        return "", "Produkttyp '{}' ist keinem Filter zugeordnet".format(product_type)

    def format_general(self, value, field_id, mask, grouping=True):
        for option in self.general_rules.get(field_id, []):
            if mask is not None and "masken" in option and mask not in option["masken"]:
                continue
            if option["type"] == "gruppierungen" and not grouping:
                continue
            value = formatters[option["type"]](value, option)
        return self.__yes_no(clean(value))

    def __yes_no(self, value):
        return {"yes": "Ja", "ja": "Ja", "no": "Nein", "nein": "Nein"}.get(value.lower(), value)

    def __format_for_filter(self, definition, value, field_id, mask):
        # Eine passende Regel des Filters gilt vor den allgemeinen Formatierungen
        for rule in definition["replacements"]:
            if field_id not in rule["felder"]:
                continue
            before = [clean(v).lower() for v in rule["vorher"]]
            option = rule.get("option")
            lower = value.lower()
            if option is None and lower in before \
                    or option == "contains" and any(b in lower for b in before):
                return self.__yes_no(clean(rule["nachher"]))
        return self.format_general(value, field_id, mask)

    def __temperature(self, techdata):
        limits = [techdata.get(TEMPERATURE_FROM, ""), techdata.get(TEMPERATURE_TO, "")]
        if all(self.is_empty(limit) for limit in limits):
            return "", None
        numbers = [number(limit) for limit in limits]
        if None not in numbers:
            return "|".join(numbers), None
        # Zwei Zonen oder umschaltbar ("-24 / -1" bis "-18 / +8"): von der tiefsten
        # bis zur höchsten Temperatur. Im Wortlaut bleiben sie bei den übrigen Merkmalen.
        zones = [zone_temperatures(limit) for limit in limits]
        if None in zones:
            return "", "Temperaturbereich '{}' bis '{}' ist nicht vollständig".format(*limits)
        temperatures = sorted(zones[0] + zones[1], key=float)
        return temperatures[0] + "|" + temperatures[-1], None

    def values(self, prod_fields):
        """Filter, Werte für den Filter, übrige Merkmale und Hinweise eines Artikels.

        Ein Merkmal steht entweder im Filter oder bei den übrigen, nie in beiden. Lässt
        es sich für den Filter nicht verwenden, bleibt es bei den übrigen erhalten.
        """
        techdata = self.techdata(prod_fields)
        mask = prod_fields.get(MASK)
        filter_name, hint = self.assign(prod_fields, techdata)
        hints = [hint] if hint else []
        filter_values = {}
        used = set()

        if filter_name:
            definition = self.filters[filter_name]
            for field_id, name in definition["fields"].items():
                if techdata.get(field_id, "") == "":
                    continue
                # Leere Angaben erst danach prüfen: Regeln wie "nicht vorhanden" -> "ohne
                # Aufkantung" machen daraus einen Wert
                value = self.__format_for_filter(definition, techdata[field_id], field_id, mask)
                if self.is_empty(value):
                    continue
                if name in definition["numbers"]:
                    numeric_value = number(value)
                    if numeric_value is None:
                        hints.append("{} = '{}' ist keine Zahl".format(name, value))
                        continue
                    value = numeric_value
                if name in definition["allowed"] and value not in definition["allowed"][name]:
                    hints.append("{} = '{}' ist im Filter nicht vorgesehen".format(name, value))
                    continue
                filter_values[name] = value
                used.add(field_id)
            for name, field_ids in definition["largest"].items():
                lengths = []
                for field_id in field_ids:
                    if self.is_empty(techdata.get(field_id, "")):
                        continue
                    result = length(techdata[field_id])
                    if result is None:
                        hints.append("{}: '{}' ist keine Länge".format(name, techdata[field_id]))
                    else:
                        lengths.append(result)
                if lengths:
                    # Die einzelnen Schenkel bleiben als übrige Merkmale erhalten
                    filter_values[name] = str(max(lengths))
            if definition["temperature"]:
                value, hint = self.__temperature(techdata)
                if hint:
                    hints.append(hint)
                if value:
                    filter_values[TEMPERATURE_FIELD] = value
                    used.update(f for f in (TEMPERATURE_FROM, TEMPERATURE_TO)
                        if number(techdata.get(f, "")) is not None)

        remaining = {}
        for field_id, value in techdata.items():
            if field_id in used or self.is_empty(value):
                continue
            value = self.format_general(value, field_id, mask, grouping=False)
            if not self.is_empty(value):
                remaining[field_id] = value
        return filter_name, filter_values, remaining, hints
