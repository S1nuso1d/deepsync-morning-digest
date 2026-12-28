"""Business settings and optional expense data for the digest."""
from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

SKU_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")

@dataclass(frozen=True)
class Thresholds:
    ad_share: float = 15
    stock_days: float = 7
    drop_percent: float = 30
    min_orders: int = 5

@dataclass(frozen=True)
class Costs:
    cogs: int
    commission: int
    logistics: int
    returns: int

    def contribution(self, revenue: int, advertising: int) -> int:
        return revenue - advertising - self.cogs - self.commission - self.logistics - self.returns

def records(path: Path, fields: tuple[str, ...]):
    with Path(path).open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != fields:
            raise ValueError(f"{path.name}: нужны столбцы {', '.join(fields)}")
        for line, item in enumerate(reader, 2):
            if None in item or any(x is None or not x.strip() for x in item.values()):
                raise ValueError(f"{path.name}, строка {line}: неполное поле")
            yield line, item

def load_thresholds(path: Path) -> dict[str, Thresholds]:
    result = {}
    fields = ("sku", "ad_share_limit", "stock_days_limit", "drop_percent", "min_base_orders")
    for line, item in records(path, fields):
        try:
            sku = item["sku"].strip()
            ad, stock, drop = (float(item[k]) for k in fields[1:4])
            orders = int(item["min_base_orders"])
            if (not SKU_RE.fullmatch(sku) or sku in result
                    or not all(math.isfinite(n) for n in (ad, stock, drop))
                    or not (0 < ad <= 100 and 0 < stock <= 365 and 0 < drop <= 100 and orders > 0)):
                raise ValueError
            result[sku] = Thresholds(ad, stock, drop, orders)
        except (ValueError, TypeError):
            raise ValueError(f"Пороги, строка {line}: неверный диапазон или дубликат") from None
    return result

def load_economics(path: Path) -> dict[tuple[date, str], Costs]:
    result = {}
    fields = ("date","sku","cogs","commission","logistics","return_cost")
    for line, item in records(path, fields):
        try:
            day = date.fromisoformat(item["date"])
            sku = item["sku"].strip()
            numbers = tuple(int(item[k]) for k in fields[2:])
            key = (day, sku)
            if not SKU_RE.fullmatch(sku) or key in result or any(n < 0 for n in numbers):
                raise ValueError
            result[key] = Costs(*numbers)
        except (TypeError, ValueError):
            raise ValueError(f"Расходы, строка {line}: неверное значение или дубликат") from None
    return result

def data_quality(rows, *, as_of: date, expected_skus=()) -> dict:
    if not rows:
        raise ValueError("CSV пуст")
    latest = max(r.date for r in rows)
    age = (as_of - latest).days
    if age < 1:
        raise ValueError("Последний день ещё не завершён или находится в будущем")
    seen = {r.sku for r in rows}
    return {"as_of":as_of.isoformat(), "age_days":age, "stale":age>1,
            "missing_skus":sorted(set(expected_skus)-seen)}