#!/usr/bin/env python3
"""Заполнение таблиц БД магазина с подписками тестовыми данными.

Настоящие данные (названия, бренды, КБЖУ, добавки, штрихкоды) берутся из
Open Food Facts (https://world.openfoodfacts.org, лицензия ODbL) — выгрузка
для России. Остальное (поставщики, пользователи, заказы, партии, цены)
генерируется случайно с фиксированным seed, чтобы результат был воспроизводим.

    python3 scripts/generate_seed.py             # вставить данные в БД
    python3 scripts/generate_seed.py --reset     # сначала очистить таблицы
    python3 scripts/generate_seed.py --refresh   # заново скачать из OFF

Строка подключения берётся из --dsn или переменной окружения DATABASE_URL,
по умолчанию postgresql://myuser:mypassword@localhost:5432/mydb.
"""

import argparse
import html
import json
import os
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

import psycopg2
import psycopg2.errors

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, "off_cache.json")
DEFAULT_DSN = os.environ.get(
    "DATABASE_URL", "postgresql://myuser:mypassword@localhost:5432/mydb"
)

# Таблицы, которые заполняет скрипт (нужны для --reset).
TABLES = [
    "order_item", "orders", "subscription", '"user"', "stock_batch", "supplier",
    "package_variant", "composition", "product", "sub_category", "category",
]

FIELDS = (
    "code,product_name,brands,categories_tags,quantity,energy-kcal_100g,"
    "proteins_100g,fat_100g,carbohydrates_100g,additives_tags,"
    "ingredients_analysis_tags,labels_tags"
)

TAGS = [
    "en:yogurts", "en:fermented-milk-products", "en:milks", "en:cheeses",
    "en:cottage-cheeses", "en:sour-creams", "en:butters", "en:chicken",
    "en:beef", "en:sausages", "en:hams", "en:salamis", "en:fishes",
    "en:canned-fishes", "en:vegetables", "en:frozen-vegetables", "en:fruits",
    "en:apples", "en:rices", "en:pastas", "en:wheat-flours", "en:honeys",
    "en:breads", "en:biscuits", "en:chocolates", "en:crisps", "en:potato-chips",
    "en:coffees", "en:instant-coffees", "en:teas", "en:black-teas",
    "en:waters", "en:mineral-waters", "en:fruit-juices", "en:ketchups",
    "en:mayonnaises", "en:vegetable-oils", "en:eggs",
]

# tag -> (категория, подкатегория, срок годности дней, цена за кг от, до,
#         вес по умолчанию кг, тип продажи)
MAPPING = {
    "en:yogurts":               ("Молочные продукты", "Йогурты", 14, 170, 400, 0.300, "piece"),
    "en:fermented-milk-products": ("Молочные продукты", "Кисломолочные продукты", 10, 80, 260, 0.500, "piece"),
    "en:milks":                 ("Молочные продукты", "Молоко", 10, 60, 170, 0.930, "piece"),
    "en:cheeses":               ("Молочные продукты", "Сыры", 90, 400, 1500, 0.200, "weight"),
    "en:cottage-cheeses":       ("Молочные продукты", "Творог", 7, 250, 600, 0.350, "piece"),
    "en:sour-creams":           ("Молочные продукты", "Сметана", 14, 150, 420, 0.300, "piece"),
    "en:butters":               ("Молочные продукты", "Масло сливочное", 90, 700, 1700, 0.180, "piece"),
    "en:chicken":               ("Мясо и птица", "Птица", 7, 220, 480, 1.000, "weight"),
    "en:beef":                  ("Мясо и птица", "Говядина", 10, 400, 950, 0.900, "weight"),
    "en:sausages":              ("Мясо и птица", "Колбасы", 30, 350, 900, 0.400, "weight"),
    "en:salamis":               ("Мясо и птица", "Колбасы", 30, 500, 1200, 0.350, "weight"),
    "en:hams":                  ("Мясо и птица", "Ветчина", 30, 300, 800, 0.400, "weight"),
    "en:fishes":                ("Рыба и морепродукты", "Рыба", 5, 250, 900, 0.800, "weight"),
    "en:canned-fishes":         ("Рыба и морепродукты", "Рыбные консервы", 730, 200, 520, 0.220, "piece"),
    "en:vegetables":            ("Овощи и фрукты", "Овощи", 20, 40, 200, 0.800, "weight"),
    "en:frozen-vegetables":     ("Овощи и фрукты", "Овощи", 180, 90, 320, 0.400, "piece"),
    "en:fruits":                ("Овощи и фрукты", "Фрукты", 15, 80, 300, 1.000, "weight"),
    "en:apples":                ("Овощи и фрукты", "Фрукты", 30, 90, 250, 1.000, "weight"),
    "en:rices":                 ("Бакалея", "Крупы", 540, 80, 250, 0.800, "piece"),
    "en:pastas":                ("Бакалея", "Макароны", 540, 90, 300, 0.450, "piece"),
    "en:wheat-flours":          ("Бакалея", "Мука", 365, 50, 130, 2.000, "piece"),
    "en:honeys":                ("Бакалея", "Мёд", 730, 400, 1500, 0.350, "piece"),
    "en:breads":                ("Хлеб и выпечка", "Хлеб", 5, 60, 200, 0.400, "piece"),
    "en:biscuits":              ("Снеки и сладости", "Печенье", 180, 250, 800, 0.300, "piece"),
    "en:chocolates":            ("Снеки и сладости", "Шоколад", 270, 600, 1800, 0.090, "piece"),
    "en:crisps":                ("Снеки и сладости", "Чипсы", 180, 400, 1100, 0.080, "piece"),
    "en:potato-chips":          ("Снеки и сладости", "Чипсы", 180, 400, 1100, 0.080, "piece"),
    "en:coffees":               ("Напитки", "Кофе", 365, 1500, 5000, 0.250, "piece"),
    "en:instant-coffees":       ("Напитки", "Кофе", 365, 1200, 4000, 0.100, "piece"),
    "en:teas":                  ("Напитки", "Чай", 730, 700, 3000, 0.100, "piece"),
    "en:black-teas":            ("Напитки", "Чай", 730, 700, 3000, 0.100, "piece"),
    "en:waters":                ("Напитки", "Вода", 365, 20, 80, 1.500, "piece"),
    "en:mineral-waters":        ("Напитки", "Вода", 365, 30, 100, 1.500, "piece"),
    "en:fruit-juices":          ("Напитки", "Соки", 180, 80, 250, 0.970, "piece"),
    "en:ketchups":              ("Соусы и масла", "Кетчуп", 365, 120, 400, 0.350, "piece"),
    "en:mayonnaises":           ("Соусы и масла", "Майонез", 180, 150, 450, 0.400, "piece"),
    "en:vegetable-oils":        ("Соусы и масла", "Растительное масло", 365, 200, 700, 0.900, "piece"),
    "en:eggs":                  ("Яйца", "Куриные яйца", 25, 120, 350, 0.500, "piece"),
}

# Порядок важен: сначала узкие категории, потом широкие.
PRIORITY = [
    "en:cottage-cheeses", "en:sour-creams", "en:butters", "en:cheeses",
    "en:yogurts", "en:fermented-milk-products", "en:milks",
    "en:hams", "en:salamis", "en:sausages", "en:chicken", "en:beef",
    "en:canned-fishes", "en:fishes",
    "en:frozen-vegetables", "en:vegetables", "en:apples", "en:fruits",
    "en:honeys", "en:rices", "en:pastas", "en:wheat-flours",
    "en:breads", "en:chocolates", "en:biscuits", "en:crisps", "en:potato-chips",
    "en:coffees", "en:instant-coffees", "en:teas", "en:black-teas",
    "en:waters", "en:mineral-waters", "en:fruit-juices",
    "en:ketchups", "en:mayonnaises", "en:vegetable-oils",
    "en:eggs",
]

SURNAMES_M = ["Иванов", "Смирнов", "Кузнецов", "Попов", "Васильев", "Петров",
              "Соколов", "Михайлов", "Новиков", "Фёдоров", "Морозов", "Волков",
              "Алексеев", "Лебедев", "Семёнов", "Егоров", "Павлов", "Козлов",
              "Степанов", "Николаев", "Орлов", "Андреев", "Макаров", "Никитин",
              "Захаров", "Зайцев", "Соловьёв", "Борисов", "Яковлев", "Григорьев"]
NAMES_M = ["Александр", "Дмитрий", "Максим", "Сергей", "Андрей", "Алексей",
           "Артём", "Илья", "Кирилл", "Михаил", "Никита", "Матвей", "Роман",
           "Егор", "Иван", "Денис", "Евгений", "Даниил", "Тимофей", "Владислав"]
PATRONYMICS_M = ["Александрович", "Дмитриевич", "Сергеевич", "Андреевич",
                 "Алексеевич", "Михайлович", "Иванович", "Петрович",
                 "Николаевич", "Владимирович", "Юрьевич", "Олегович"]
SURNAMES_F = ["Иванова", "Смирнова", "Кузнецова", "Попова", "Васильева",
              "Петрова", "Соколова", "Михайлова", "Новикова", "Фёдорова",
              "Морозова", "Волкова", "Алексеева", "Лебедева", "Семёнова",
              "Егорова", "Павлова", "Козлова", "Степанова", "Николаева"]
NAMES_F = ["Анна", "Мария", "Елена", "Ольга", "Наталья", "Ирина", "Татьяна",
           "Светлана", "Екатерина", "Юлия", "Дарья", "Алина", "Ксения",
           "Виктория", "Полина", "София", "Валентина", "Людмила", "Вера", "Марина"]
PATRONYMICS_F = ["Александровна", "Дмитриевна", "Сергеевна", "Андреевна",
                 "Алексеевна", "Михайловна", "Ивановна", "Петровна",
                 "Николаевна", "Владимировна", "Юрьевна", "Олеговна"]

CITIES = [("г. Москва", 495), ("г. Санкт-Петербург", 812), ("г. Казань", 843),
          ("г. Новосибирск", 383), ("г. Екатеринбург", 343), ("г. Нижний Новгород", 831),
          ("г. Краснодар", 861), ("г. Самара", 846)]

STREETS = ["ул. Ленина", "ул. Гагарина", "ул. Пушкина", "пр-т Мира",
           "ул. Советская", "ул. Кирова", "ул. Садовая", "ул. Лесная",
           "ул. Центральная", "ул. Молодёжная"]

SUPPLIERS = [
    ("ООО «Молочный дом»", "Оптовые поставки молочной продукции", "molochny-dom.ru"),
    ("ООО «Хлеб-Соль»", "Хлебобулочные изделия и выпечка", "hleb-sol.ru"),
    ("АО «Рыбторг»", "Свежая и замороженная рыба", "rybtorg.ru"),
    ("ООО «АгроПродукт»", "Овощи, фрукты, зелень", "agroproduct.ru"),
    ("ООО «Мясной двор»", "Мясо и мясные полуфабрикаты", "myasnoy-dvor.ru"),
    ("ООО «Кофейная компания»", "Кофе, чай, какао", "coffee-company.ru"),
    ("АО «ПродСнаб»", "Бакалея и консервы", "prodsnab.ru"),
    ("ООО «Северная рыба»", "Рыбные консервы и пресервы", "severnaya-ryba.ru"),
    ("ООО «Свежие овощи»", "Сезонные овощи и фрукты", "fresh-veg.ru"),
    ("ООО «Сладкая лавка»", "Кондитерские изделия и снеки", "sladkaya-lavka.ru"),
    ("ООО «МаслоТорг»", "Растительные масла и соусы", "maslotorg.ru"),
    ("ООО «Ферма у дома»", "Фермерская продукция, яйца", "ferma-u-doma.ru"),
]

INTERVALS = ["weekly", "biweekly", "monthly"]
SUB_STATUSES = ["active", "paused", "cancelled"]
ORDER_STATUSES = [("completed", 55), ("processing", 20), ("new", 15), ("cancelled", 10)]


def fetch_off(refresh=False):
    if os.path.exists(CACHE) and not refresh:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)

    data = {}
    for tag in TAGS:
        url = "https://world.openfoodfacts.org/api/v2/search?" + urllib.parse.urlencode(
            {"countries_tags_en": "russia", "categories_tags": tag,
             "fields": FIELDS, "page_size": 20})
        for attempt in range(5):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "lab-seed/1.0"})
                with urllib.request.urlopen(req, timeout=45) as r:
                    data[tag] = json.load(r).get("products", [])
                break
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504):
                    time.sleep(3 * (attempt + 1))
                    continue
                raise
            except Exception:
                time.sleep(3 * (attempt + 1))
        time.sleep(1.2)

    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data


def parse_weight(qty, default):
    if not qty:
        return default
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(kg|g|ml|l|кг|г|мл|л)\b", str(qty), re.I)
    if not m:
        return default
    value = float(m.group(1).replace(",", "."))
    unit = m.group(2).lower()
    if unit in ("g", "г"):
        value /= 1000
    elif unit in ("ml", "мл"):
        value /= 1000
    if value < 0.05 or value > 30:
        return default
    return round(value, 3)


def money(x):
    """Округление до копеек без появления 0.29499999 из-за двоичной арифметики."""
    return round(x + 1e-9, 2)


def inn10(rnd):
    digits = [rnd.randint(1, 9)] + [rnd.randint(0, 9) for _ in range(8)]
    weights = [2, 4, 10, 3, 5, 9, 4, 6, 8]
    control = sum(d * w for d, w in zip(digits, weights)) % 11 % 10
    return "".join(map(str, digits)) + str(control)


def vegan_flag(tags):
    if "en:vegan" in tags:
        return True
    if "en:non-vegan" in tags:
        return False
    return None


# Категории Open Food Facts, однозначно указывающие на содержание глютена.
GLUTEN_CATEGORIES = {
    "en:breads", "en:bran-bread", "en:crispbreads", "en:rye-breads",
    "en:rye-and-wheat-breads", "en:white-breads", "en:sliced-breads",
    "en:breaded-products", "en:bread-flours", "en:wheat-bread-flour",
    "en:pastas", "en:dry-pastas", "en:cereal-pastas", "en:durum-wheat-pasta",
    "en:durum-wheat-pasta-vysshiy-sort-gost", "en:durum-wheat-spaghetti",
    "en:egg-pastas", "en:pastas-and-dumplings",
    "en:wheat-flours", "en:flours", "en:cereal-flours", "en:whole-wheat-flours",
    "en:biscuits", "en:biscuits-and-cakes", "en:biscuits-and-crackers",
    "en:chocolate-biscuits", "en:filled-biscuits", "en:drop-cookies",
    "en:chocolate-covered-biscuits", "en:oatmeal-biscuits",
    "en:cakes", "en:chocolate-cakes", "en:chocolate-based-cakes",
    "en:waffles", "en:pies", "en:croutons",
}


def gluten_flag(labels, categories):
    if "en:contains-gluten" in labels:
        return True
    if "en:no-gluten" in labels or "en:gluten-free" in labels:
        return False
    if set(categories) & GLUTEN_CATEGORIES:
        return True
    return None


def sugar_flag(carbs):
    if carbs is None:
        return None
    if carbs >= 12:
        return True
    if carbs <= 3:
        return False
    return None


def seed(cur, rnd, data, users_count):
    depts = {}
    for tag in TAGS:
        dept, sub, *_ = MAPPING[tag]
        depts.setdefault(dept, set()).add(sub)

    cat_id = {}
    for dept in sorted(depts):
        cur.execute(
            "INSERT INTO category (name, description) VALUES (%s, %s) RETURNING id",
            (dept, f"Раздел каталога: {dept.lower()}"),
        )
        cat_id[dept] = cur.fetchone()[0]

    sub_id = {}
    for dept in sorted(depts):
        for sub in sorted(depts[dept]):
            cur.execute(
                "INSERT INTO sub_category (name, description, parent_id) "
                "VALUES (%s, %s, %s) RETURNING id",
                (sub, f"{sub}, {dept.lower()}", cat_id[dept]),
            )
            sub_id[sub] = cur.fetchone()[0]

    products = []
    seen_codes = set()
    per_sub = {}
    for tag in TAGS:
        for p in data.get(tag, []):
            eff = tag
            cats = p.get("categories_tags")
            if isinstance(cats, list):
                for cand in PRIORITY:
                    if cand in cats:
                        eff = cand
                        break

            dept, sub, shelf, p_lo, p_hi, w_def, sale_type = MAPPING[eff]
            if per_sub.get(sub, 0) >= 8:
                continue

            name = html.unescape(p.get("product_name") or "").strip()
            kcal = p.get("energy-kcal_100g")
            if not name or kcal is None:
                continue
            code = str(p.get("code") or "")
            if code and code in seen_codes:
                continue
            if code:
                seen_codes.add(code)

            weight = parse_weight(p.get("quantity"), w_def)
            price_per_kg = rnd.uniform(p_lo, p_hi)
            price = round(max(19.0, price_per_kg * weight), 2)
            per_sub[sub] = per_sub.get(sub, 0) + 1

            products.append({
                "name": name[:200],
                "brand": html.unescape((p.get("brands") or "").split(",")[0]).strip()[:100] or None,
                "description": f"{name}. Производитель: {p.get('brands') or 'не указан'}.",
                "shelf": shelf,
                "sub_id": sub_id[sub],
                "kcal": round(float(kcal), 2),
                "proteins": p.get("proteins_100g"),
                "fats": p.get("fat_100g"),
                "carbs": p.get("carbohydrates_100g"),
                "additives": ", ".join(t.replace("en:", "").replace("-", " ")
                                       for t in p.get("additives_tags") or []) or None,
                "vegan": vegan_flag(p.get("ingredients_analysis_tags") or []),
                "gluten": gluten_flag(p.get("labels_tags") or [],
                                     p.get("categories_tags") or []),
                "sugar": sugar_flag(p.get("carbohydrates_100g")),
                "sku": (code if code and len(code) <= 50 else None),
                "weight": weight,
                "price": price,
                "sale_type": sale_type,
            })

    variants = []
    sku_seq = 0
    for p in products:
        cur.execute(
            "INSERT INTO product (category_id, name, description, brand, shelf_life_days) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (p["sub_id"], p["name"], p["description"], p["brand"], p["shelf"]),
        )
        product_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO composition (product_id, calories, proteins, fats, carbs, additives, "
            "has_sugar, is_vegan, has_gluten) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (product_id, p["kcal"], p["proteins"], p["fats"], p["carbs"],
             p["additives"], p["sugar"], p["vegan"], p["gluten"]),
        )

        sku = p["sku"]
        if not sku:
            sku_seq += 1
            sku = f"SKU-{sku_seq:05d}"
        cur.execute(
            "INSERT INTO package_variant (product_id, sku, weight, price, wholesale_discount, sale_type) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (product_id, sku, p["weight"], money(p["price"]),
             money(rnd.uniform(5, 18)), p["sale_type"]),
        )
        variants.append({
            "id": cur.fetchone()[0],
            "price": p["price"],
            "shelf": p["shelf"],
        })

    suppliers = []
    for name, details, domain in SUPPLIERS:
        area = rnd.choice(CITIES)[1]
        phone = f"+7 ({area}) {rnd.randint(200, 999)}-{rnd.randint(10, 99)}-{rnd.randint(10, 99)}"
        cur.execute(
            "INSERT INTO supplier (name, details, phone, email, inn) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (name, details, phone, f"sales@{domain}", inn10(rnd)),
        )
        suppliers.append({"id": cur.fetchone()[0]})

    today = date(2026, 11, 21)
    batches = 0
    for v in variants:
        for _ in range(rnd.randint(1, 3)):
            sup = rnd.choice(suppliers)
            prod_date = today - timedelta(days=rnd.randint(1, 45))
            exp_date = prod_date + timedelta(days=v["shelf"] + rnd.randint(0, 30))
            quantity = rnd.choice([0, rnd.randint(5, 60), rnd.randint(60, 400)])
            cur.execute(
                "INSERT INTO stock_batch (package_variant_id, supplier_id, batch_number, "
                "production_date, expiry_date, quantity) VALUES (%s, %s, %s, %s, %s, %s)",
                (v["id"], sup["id"], f"П-{prod_date:%y%m}-{rnd.randint(1000, 9999)}",
                 prod_date, exp_date, quantity),
            )
            batches += 1

    users = []
    used_phones = set()
    for _ in range(users_count):
        if rnd.random() < 0.55:
            full_name = f"{rnd.choice(SURNAMES_M)} {rnd.choice(NAMES_M)} {rnd.choice(PATRONYMICS_M)}"
        else:
            full_name = f"{rnd.choice(SURNAMES_F)} {rnd.choice(NAMES_F)} {rnd.choice(PATRONYMICS_F)}"

        while True:
            phone = f"+7 9{rnd.randint(10, 99)} {rnd.randint(100, 999)}-{rnd.randint(10, 99)}-{rnd.randint(10, 99)}"
            if phone not in used_phones:
                used_phones.add(phone)
                break

        city, _ = rnd.choice(CITIES)
        address = f"{city}, {rnd.choice(STREETS)}, д. {rnd.randint(1, 120)}, кв. {rnd.randint(1, 300)}"
        is_legal = rnd.random() < 0.15
        registered = datetime(2024, 1, 1) + timedelta(
            days=rnd.randint(0, 680), hours=rnd.randint(0, 23), minutes=rnd.randint(0, 59))
        profile = '{"source": "web"}' if rnd.random() < 0.3 else None

        cur.execute(
            'INSERT INTO "user" (full_name, phone, address, profile_data, is_legal_entity, registered_at) '
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (full_name, phone, address, profile, is_legal, registered),
        )
        users.append({"id": cur.fetchone()[0], "address": address})

    subs = 0
    for u in users:
        if rnd.random() > 0.45:
            continue
        subs += 1
        status = rnd.choices(SUB_STATUSES, weights=[6, 2, 2])[0]
        interval = rnd.choice(INTERVALS)
        next_date = (today + timedelta(days=rnd.randint(1, 30))) if status == "active" else None
        cur.execute(
            "INSERT INTO subscription (user_id, delivery_interval, status, next_delivery_date) "
            "VALUES (%s, %s, %s, %s)",
            (u["id"], interval, status, next_date),
        )

    statuses = [s for s, w in ORDER_STATUSES]
    weights = [w for _, w in ORDER_STATUSES]
    orders = 0
    items = 0
    for u in users:
        if rnd.random() > 0.7:
            continue
        for _ in range(rnd.randint(1, 3)):
            created = datetime(2026, 5, 1) + timedelta(
                days=rnd.randint(0, 200), hours=rnd.randint(8, 22), minutes=rnd.randint(0, 59))
            status = rnd.choices(statuses, weights=weights)[0]
            order_items = []
            for _ in range(rnd.randint(1, 4)):
                v = rnd.choice(variants)
                qty = rnd.randint(1, 4)
                price = v["price"]
                if rnd.random() < 0.2:
                    price = round(price * 0.95, 2)
                price = max(0.01, price)
                order_items.append((v["id"], qty, price))
            total = round(sum(qty * price for _, qty, price in order_items), 2)

            cur.execute(
                "INSERT INTO orders (user_id, delivery_address, created_at, total_cost, status) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (u["id"], u["address"], created, money(total), status),
            )
            order_id = cur.fetchone()[0]
            orders += 1
            for variant_id, qty, price in order_items:
                cur.execute(
                    "INSERT INTO order_item (order_id, package_variant_id, quantity, price) "
                    "VALUES (%s, %s, %s, %s)",
                    (order_id, variant_id, qty, money(price)),
                )
                items += 1

    return {
        "category": len(cat_id),
        "sub_category": len(sub_id),
        "product": len(products),
        "package_variant": len(variants),
        "supplier": len(suppliers),
        "stock_batch": batches,
        "user": len(users),
        "subscription": subs,
        "orders": orders,
        "order_item": items,
    }


def main():
    ap = argparse.ArgumentParser(description="Заполняет таблицы БД тестовыми данными.")
    ap.add_argument("--dsn", default=DEFAULT_DSN, help="строка подключения к PostgreSQL")
    ap.add_argument("--refresh", action="store_true", help="заново скачать данные из Open Food Facts")
    ap.add_argument("--users", type=int, default=60, help="сколько пользователей сгенерировать")
    ap.add_argument("--reset", action="store_true", help="очистить таблицы перед заполнением")
    args = ap.parse_args()

    rnd = random.Random(20261121)
    data = fetch_off(args.refresh)

    conn = psycopg2.connect(args.dsn)
    try:
        with conn, conn.cursor() as cur:
            if args.reset:
                cur.execute("TRUNCATE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE")
            counts = seed(cur, rnd, data, args.users)
    except psycopg2.errors.UniqueViolation:
        raise SystemExit("Таблицы уже заполнены, запустите с --reset")
    finally:
        conn.close()

    print("Готово, данные записаны в БД")
    for table, n in counts.items():
        print(f"  {table:<16} {n}")


if __name__ == "__main__":
    main()
