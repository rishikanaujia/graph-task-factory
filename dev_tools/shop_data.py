"""The made-up Shop retail data, generated from a fixed seed, for the development databases and the sample.

Both `seed_postgres.py` and `make_sample.py` take their rows from here, so the
PostgreSQL development database and the SQLite sample shipped in `examples/`
hold the same made-up shop. Nothing in it is anybody's data: every name is
put together from the short lists below, and every email address is at
example.com.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from typing import Any

REGIONS = [
    ("NE", "North East", "United Kingdom"), ("NW", "North West", "United Kingdom"), ("LDN", "London", "United Kingdom"),
    ("SC", "Scotland", "United Kingdom"), ("WA", "Wales", "United Kingdom"), ("DUB", "Dublin", "Ireland"),
    ("CRK", "Cork", "Ireland"), ("IDF", "Île-de-France", "France"),
]  # fmt: skip
CATEGORIES = [
    ("Running Shoes", "Footwear"), ("Walking Boots", "Footwear"), ("Sandals", "Footwear"), ("Rain Jackets", "Clothing"),
    ("Base Layers", "Clothing"), ("Fleeces", "Clothing"), ("Tents", "Camping"), ("Sleeping Bags", "Camping"),
    ("Stoves", "Camping"), ("Day Packs", "Bags"), ("Travel Bags", "Bags"), ("Head Torches", "Accessories"),
    ("Water Bottles", "Accessories"), ("Maps & Guides", "Accessories"),
]  # fmt: skip
ADJECTIVES = ["Alpine", "Coastal", "Summit", "Trail", "Ridge", "Harbour", "Moorland", "Glen", "Fell", "Tarn"]
SEGMENTS = ["Consumer", "Club Member", "Trade", "Education"]
TIERS = ["Bronze", "Silver", "Gold", None]
CHANNELS = ["In Store", "Web", "Mobile App", "Phone"]
PAYMENTS = ["Card", "Cash", "Gift Card", "Account"]
STATUSES = ["delivered"] * 6 + ["shipped", "placed", "returned", "cancelled"]
REASONS = ["Wrong size", "Faulty", "Changed mind", "Arrived late", "Not as described"]
FORMATS = ["High Street", "Retail Park", "Outlet"]
FIRST = ["Ada", "Ben", "Cara", "Dev", "Elin", "Finn", "Gwen", "Hari", "Isla", "Jon", "Kit", "Lena", "Milo", "Nia"]
LAST = ["Archer", "Bell", "Cole", "Drake", "Ellis", "Frost", "Grant", "Hale", "Ives", "Joyce", "Kerr", "Lowe"]

# The order tables are filled in, parents first, so that every key a row names already exists.
TABLES = ("regions", "stores", "categories", "suppliers", "products", "customers", "orders", "order_lines", "returns")


def generate(orders: int) -> dict[str, list[tuple[Any, ...]]]:
    """Every table's rows. A product's attributes are a dict; each writer stores it as its database stores JSON."""
    rng = random.Random(11)  # noqa: S311 - made-up data, not a secret
    start = date(2024, 1, 1)
    rows: dict[str, list[tuple[Any, ...]]] = {"regions": list(REGIONS)}
    rows["stores"] = [
        (i, f"{rng.choice(ADJECTIVES)} Outdoors {REGIONS[i % 8][1]} {i}", REGIONS[i % 8][0], FORMATS[i % 3],
         start - timedelta(days=rng.randrange(200, 4000)), i % 9 != 0)
        for i in range(1, 41)
    ]  # fmt: skip
    rows["categories"] = [(i, name, dept) for i, (name, dept) in enumerate(CATEGORIES, 1)]
    countries = ["United Kingdom", "Ireland", "France", "Germany", "Portugal", "Vietnam"]
    rows["suppliers"] = [(i, f"{LAST[i % 12]} & {LAST[(i * 5) % 12]} Supply {i}", countries[i % 6], "ABC"[i % 3])
                         for i in range(1, 31)]  # fmt: skip
    products = [
        (i, f"{rng.choice(ADJECTIVES)} {CATEGORIES[i % 14][0][:-1]} {i}", i % 14 + 1, rng.randrange(1, 31),
         round(rng.uniform(4, 320), 2), i % 17 == 0,
         {"colour": rng.choice(["red", "blue", "green", "black"]), "weight_g": rng.randrange(80, 3000)})
        for i in range(1, 401)
    ]  # fmt: skip
    rows["products"] = products
    rows["customers"] = [
        (i, f"{rng.choice(FIRST)} {rng.choice(LAST)}", f"customer{i}@example.com", SEGMENTS[min(rng.randrange(7), 3)],
         rng.choice(REGIONS)[0], start - timedelta(days=rng.randrange(0, 2500)), rng.choice(TIERS))
        for i in range(1, 3001)
    ]  # fmt: skip
    order_rows, lines, returns = [], [], []
    for i in range(1, orders + 1):
        status = rng.choice(STATUSES)
        placed = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=rng.randrange(0, 60 * 24 * 700))  # noqa: UP017
        order_rows.append((i, rng.randrange(1, 3001), rng.randrange(1, 41), status, rng.choice(CHANNELS), placed,
                           rng.choice(PAYMENTS)))  # fmt: skip
        total = 0.0
        for line in range(1, rng.randrange(1, 5) + 1):
            product = rng.choice(products)
            quantity = rng.randrange(1, 4)
            amount = round(float(product[4]) * quantity, 2)
            total += amount
            lines.append((i, line, product[0], quantity, amount))
        if status == "returned":
            returns.append((len(returns) + 1, i, rng.choice(REASONS), round(total, 2),
                            placed.date() + timedelta(days=rng.randrange(1, 30))))  # fmt: skip
    rows["orders"], rows["order_lines"], rows["returns"] = order_rows, lines, returns
    return rows
