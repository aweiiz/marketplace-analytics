"""Бизнес-операции и отчёт. Все суммы внутри - целые копейки."""
import sqlite3
from decimal import Decimal

from .db import REPORT_SQL
from .fifo import Lot, NotEnoughStock, Return, Sale, allocate

EXPENSE_TYPES = ("commission", "logistics", "ads")
ADDITIVE = ("qty", "revenue", "cogs", *EXPENSE_TYPES)


class BusinessError(Exception):
    """Ошибка, текст которой можно показать пользователю."""


def kopecks(rub: Decimal) -> int:
    return int((rub * 100).to_integral_exact())


def ru_date(iso: str) -> str:
    return ".".join(reversed(iso.split("-")))


def rebuild_fifo(con: sqlite3.Connection, product_id: int) -> None:
    """Пересобрать списания товара с нуля.

    Операция задним числом меняет себестоимость всех следующих продаж,
    поэтому пересчитывается вся цепочка, а не только новая строка.
    """
    lots = [Lot(*r) for r in con.execute(
        "SELECT id, date, qty, unit_cost FROM purchases WHERE product_id = ?", (product_id,))]
    sales = [Sale(*r) for r in con.execute(
        "SELECT id, date, qty FROM sales WHERE product_id = ?", (product_id,))]
    returns = [Return(*r) for r in con.execute("""
        SELECT r.id, r.sale_id, r.date, r.qty FROM returns r JOIN sales s ON s.id = r.sale_id
        WHERE s.product_id = ? AND r.resellable = 1""", (product_id,))]
    try:
        rows = allocate(lots, sales, returns)
    except NotEnoughStock as e:
        raise BusinessError(
            f"Не хватает товара: для продажи от {ru_date(e.sale.date)} ({e.sale.qty} шт.) "
            f"недостаёт {e.missing} шт. Сначала добавьте поступление не позже этой даты."
        ) from e
    con.execute(
        "DELETE FROM fifo_allocations WHERE sale_id IN (SELECT id FROM sales WHERE product_id = ?)",
        (product_id,))
    con.executemany("INSERT INTO fifo_allocations VALUES (?, ?, ?, ?, ?)",
                    [(a.sale_id, a.purchase_id, a.return_id, a.qty, a.unit_cost) for a in rows])


def _product_id(con, name: str) -> int | None:
    row = con.execute("SELECT id FROM products WHERE name = ?", (name,)).fetchone()
    return row["id"] if row else None


def add_purchase(con, *, date: str, product: str, qty: int, unit_cost: Decimal) -> int:
    pid = _product_id(con, product)
    if pid is None:
        pid = con.execute("INSERT INTO products(name) VALUES (?)", (product,)).lastrowid
    new_id = con.execute(
        "INSERT INTO purchases(date, product_id, qty, unit_cost) VALUES (?, ?, ?, ?)",
        (date, pid, qty, kopecks(unit_cost))).lastrowid
    rebuild_fifo(con, pid)
    return new_id


def add_sale(con, *, date: str, marketplace: str, product: str, qty: int, unit_price: Decimal,
             commission: Decimal, logistics: Decimal, ads: Decimal, external_id: str | None = None) -> int:
    pid = _product_id(con, product)
    if pid is None:
        raise BusinessError(f"Товар «{product}» не найден. Сначала добавьте его поступление.")
    if not con.execute("SELECT 1 FROM marketplaces WHERE code = ?", (marketplace,)).fetchone():
        raise BusinessError(f"Неизвестная площадка: {marketplace}")
    new_id = con.execute(
        "INSERT INTO sales(date, marketplace, product_id, qty, unit_price, external_id) VALUES (?, ?, ?, ?, ?, ?)",
        (date, marketplace, pid, qty, kopecks(unit_price), external_id)).lastrowid
    con.executemany("INSERT INTO expenses(sale_id, type, amount) VALUES (?, ?, ?)", [
        (new_id, "commission", kopecks(commission)),
        (new_id, "logistics", kopecks(logistics)),
        (new_id, "ads", kopecks(ads)),
    ])
    rebuild_fifo(con, pid)
    return new_id


def check_returns(con, sale_id: int) -> None:
    """Вернуть можно не больше проданного и не раньше продажи."""
    r = con.execute("""
        SELECT s.qty AS sold, s.date AS sold_at, SUM(r.qty) AS returned, MIN(r.date) AS first
        FROM sales s JOIN returns r ON r.sale_id = s.id WHERE s.id = ? GROUP BY s.id""", (sale_id,)).fetchone()
    if r and r["returned"] > r["sold"]:
        raise BusinessError(f"Возвратов больше, чем продано: продано {r['sold']} шт., возвращено {r['returned']} шт.")
    if r and r["first"] < r["sold_at"]:
        raise BusinessError(f"Возврат не может быть раньше продажи от {ru_date(r['sold_at'])}.")


def add_return(con, *, sale_id: int, date: str, qty: int, resellable: bool,
               commission_refund: Decimal, logistics: Decimal, external_id: str | None = None) -> int:
    sale = con.execute("SELECT product_id, marketplace FROM sales WHERE id = ?", (sale_id,)).fetchone()
    if not sale:
        raise BusinessError("Продажа не найдена")
    new_id = con.execute("""
        INSERT INTO returns(sale_id, date, qty, resellable, commission_refund, logistics, marketplace, external_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (sale_id, date, qty, int(resellable), kopecks(commission_refund), kopecks(logistics),
         sale["marketplace"], external_id)).lastrowid
    check_returns(con, sale_id)
    rebuild_fifo(con, sale["product_id"])
    return new_id


def _finish(row: dict) -> dict:
    """Производные показатели считаются только здесь, после суммирования."""
    row["expenses"] = sum(row[t] for t in EXPENSE_TYPES)
    row["profit"] = row["revenue"] - row["cogs"] - row["expenses"]
    row["margin"] = row["profit"] / row["revenue"] if row["revenue"] > 0 else None
    return row


def _rollup(cells: list[dict], key: str | None, extra: tuple = ()) -> list[dict]:
    groups: dict = {}
    for c in cells:
        g = groups.setdefault(c[key] if key else None,
                              {**{k: c[k] for k in extra}, **dict.fromkeys(ADDITIVE, 0)})
        for f in ADDITIVE:
            g[f] += c[f]
    return sorted((_finish(g) for g in groups.values()), key=lambda g: -g["profit"])


def report(con, date_from=None, date_to=None, product_id=None, marketplace=None) -> dict:
    params = {"date_from": date_from, "date_to": date_to,
              "product_id": product_id, "marketplace": marketplace}
    cells = [dict(r) for r in con.execute(REPORT_SQL, params)]
    products = _rollup(cells, "product_id", ("product_id", "product"))
    marketplaces = _rollup(cells, "marketplace", ("marketplace", "marketplace_name"))
    totals = (_rollup(cells, None) or [_finish(dict.fromkeys(ADDITIVE, 0))])[0]

    # Продажи и возвраты одним списком: их сумма обязана совпасть с итогами отчёта.
    operations = [dict(r) for r in con.execute("""
        SELECT * FROM (
            SELECT 'sale' AS kind, 's' || s.id AS key, s.id AS sale_id, s.date, s.date AS sale_date,
                   s.marketplace, s.product_id, s.qty, s.unit_price, 1 AS resellable, s.external_id,
                   (SELECT COALESCE(SUM(qty), 0) FROM returns WHERE sale_id = s.id) AS returned
            FROM sales s
            UNION ALL
            SELECT 'return', 'r' || r.id, s.id, r.date, s.date,
                   s.marketplace, s.product_id, -r.qty, s.unit_price, r.resellable, r.external_id, 0
            FROM returns r JOIN sales s ON s.id = r.sale_id
        )
        WHERE (:date_from IS NULL OR date >= :date_from)
          AND (:date_to IS NULL OR date <= :date_to)
          AND (:product_id IS NULL OR product_id = :product_id)
          AND (:marketplace IS NULL OR marketplace = :marketplace)
        ORDER BY date DESC, kind, sale_id DESC""", params)]
    refs = {
        "products": [dict(r) for r in con.execute("SELECT id, name FROM products ORDER BY name")],
        "marketplaces": [dict(r) for r in con.execute("SELECT code, name FROM marketplaces ORDER BY name")],
    }
    product_names = {p["id"]: p["name"] for p in refs["products"]}
    market_names = {m["code"]: m["name"] for m in refs["marketplaces"]}
    by_key = {o["key"]: o for o in operations}
    for o in operations:
        o.update(product=product_names[o["product_id"]], marketplace_name=market_names[o["marketplace"]],
                 revenue=o["qty"] * o["unit_price"], lots=[], cogs=0, **dict.fromkeys(EXPENSE_TYPES, 0))
    for r in con.execute("""
        SELECT CASE WHEN a.return_id IS NULL THEN 's' || a.sale_id ELSE 'r' || a.return_id END AS key,
               a.qty, a.unit_cost, p.date
        FROM fifo_allocations a JOIN purchases p ON p.id = a.purchase_id
        ORDER BY p.date, p.id"""):
        if o := by_key.get(r["key"]):
            o["lots"].append({k: r[k] for k in ("date", "qty", "unit_cost")})
            o["cogs"] += r["qty"] * r["unit_cost"]
    for r in con.execute("""
        SELECT 's' || sale_id AS key, type, amount FROM expenses
        UNION ALL SELECT 'r' || id, 'commission', -commission_refund FROM returns
        UNION ALL SELECT 'r' || id, 'logistics', logistics FROM returns"""):
        if o := by_key.get(r["key"]):
            o[r["type"]] = r["amount"]
    for o in operations:
        _finish(o)

    # Остаток - состояние на конец периода; склад общий, площадка на него не влияет.
    lots = [dict(r) for r in con.execute("""
        SELECT p.id, p.date, p.product_id, pr.name AS product, p.qty, p.unit_cost,
               p.qty - COALESCE(SUM(CASE WHEN :date_to IS NULL OR COALESCE(r.date, s.date) <= :date_to THEN a.qty END), 0) AS remaining
        FROM purchases p
        JOIN products pr ON pr.id = p.product_id
        LEFT JOIN fifo_allocations a ON a.purchase_id = p.id
        LEFT JOIN sales s ON s.id = a.sale_id
        LEFT JOIN returns r ON r.id = a.return_id
        WHERE (:date_to IS NULL OR p.date <= :date_to)
          AND (:product_id IS NULL OR p.product_id = :product_id)
        GROUP BY p.id ORDER BY p.date DESC, p.id DESC""", params)]
    cogs_to_date = con.execute("""
        SELECT COALESCE(SUM(a.qty * a.unit_cost), 0)
        FROM fifo_allocations a JOIN sales s ON s.id = a.sale_id LEFT JOIN returns r ON r.id = a.return_id
        WHERE (:date_to IS NULL OR COALESCE(r.date, s.date) <= :date_to)
          AND (:product_id IS NULL OR s.product_id = :product_id)""", params).fetchone()[0]
    stock = {
        "qty": sum(x["remaining"] for x in lots),
        "value": sum(x["remaining"] * x["unit_cost"] for x in lots),
        "purchased": sum(x["qty"] * x["unit_cost"] for x in lots),
        "cogs": cogs_to_date,
    }
    stock["balanced"] = stock["purchased"] == stock["cogs"] + stock["value"]

    return {
        "totals": totals, "products": products, "marketplaces": marketplaces, "cells": [_finish(c) for c in cells],
        "operations": operations, "lots": lots, "stock": stock,
        "refs": refs,
    }
