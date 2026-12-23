import json
import os
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_VERSION = 1
REPORT_SQL = (ROOT / "sql" / "report.sql").read_text(encoding="utf-8")


def db_path() -> Path:
    return Path(os.environ.get("APP_DB", ROOT / "data" / "app.db"))


@contextmanager
def connect(write: bool = False):
    """Соединение на запрос. Запись идёт одной транзакцией: всё или ничего."""
    con = sqlite3.connect(db_path(), isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def init() -> None:
    db_path().parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path())
    old = con.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION and con.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'sales'").fetchone()
    if old:
        con.executescript("ALTER TABLE sales ADD COLUMN external_id TEXT; DROP TABLE fifo_allocations;")
    con.executescript((ROOT / "sql" / "schema.sql").read_text(encoding="utf-8"))
    empty = con.execute("SELECT COUNT(*) FROM marketplaces").fetchone()[0] == 0
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    con.close()
    if empty:
        reset_demo()
    elif old:
        _migrate_v1()


def _demo() -> dict:
    return json.loads((ROOT / "seed" / "demo.json").read_text(encoding="utf-8"))


def _add_listing(con, row: dict) -> None:
    con.execute("""INSERT OR IGNORE INTO listings
        SELECT :marketplace, :external_id, id FROM products WHERE name = :product""", row)


def _migrate_v1() -> None:
    """База первой версии: сохранить операции, добавить номера площадок и пересчитать FIFO."""
    from . import service

    demo = _demo()
    with connect(write=True) as con:
        for row in demo["listings"]:
            _add_listing(con, row)
        for row in demo["sales"]:  # иначе загрузка с площадки задвоила бы эти продажи
            con.execute("""
                UPDATE sales SET external_id = :external_id WHERE id = (
                    SELECT s.id FROM sales s JOIN products p ON p.id = s.product_id
                    WHERE s.date = :date AND s.marketplace = :marketplace AND p.name = :product
                      AND s.qty = :qty AND s.unit_price = :unit_price * 100
                    ORDER BY s.id LIMIT 1)""", row)
        for (pid,) in con.execute("SELECT id FROM products").fetchall():
            service.rebuild_fifo(con, pid)


def reset_demo() -> None:
    """Вернуть базу к данным из задания."""
    from . import service

    demo = _demo()
    with connect(write=True) as con:
        for table in ("sync_runs", "raw_events", "fifo_allocations", "returns", "expenses", "sales",
                      "listings", "purchases", "products", "marketplaces"):
            con.execute(f"DELETE FROM {table}")
        con.executemany("INSERT INTO marketplaces VALUES (:code, :name)", demo["marketplaces"])
        for row in demo["purchases"]:
            service.add_purchase(con, **{**row, "unit_cost": Decimal(row["unit_cost"])})
        for row in demo["listings"]:
            _add_listing(con, row)
        for row in demo["sales"]:
            money = {k: Decimal(row[k]) for k in ("unit_price", *service.EXPENSE_TYPES)}
            service.add_sale(con, **{**row, **money})
