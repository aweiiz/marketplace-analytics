"""Загрузка данных площадок: сырой ответ -> единый формат -> операция.

API имитируется файлами seed/api: первая загрузка получает ответ _1, следующие _2.
Поля ответов упрощены и не повторяют настоящий контракт площадок один в один.
Чтобы подключить настоящий API, достаточно заменить fetch() и поправить parse().
"""
import hashlib
import json
from datetime import datetime
from decimal import Decimal

from . import service
from .db import ROOT
from .service import EXPENSE_TYPES, BusinessError, kopecks, ru_date


class UnknownSku(BusinessError):
    def __init__(self, sku: str):
        self.sku = sku
        super().__init__(f"Неизвестный товар площадки: {sku}")


class Ozon:
    """Отправление с вложенными товарами, возвраты отдельным списком."""

    @staticmethod
    def split(response):
        for p in response["postings"]:
            for item in p["products"]:
                yield "sale", f"{p['posting_number']}:{item['sku']}", {**p, "products": [item]}
        for r in response["returns"]:
            yield "return", str(r["return_id"]), r

    @staticmethod
    def parse(kind, raw):
        if kind == "return":
            return {"sale_external_id": f"{raw['posting_number']}:{raw['sku']}", "date": raw["returned_at"][:10],
                    "qty": raw["quantity"], "resellable": raw["condition"] == "good",
                    "commission_refund": Decimal(raw["commission_refund"]), "logistics": Decimal(raw["return_delivery"])}
        item = raw["products"][0]
        return {"sku": str(item["sku"]), "date": raw["date"][:10], "qty": item["quantity"],
                "unit_price": Decimal(item["price"]), "commission": Decimal(item["commission"]),
                "logistics": Decimal(item["services"]["delivery"]), "ads": Decimal(item["services"]["promotion"])}


class Wildberries:
    """Плоский отчёт: продажа и возврат - строки одного вида, связаны через srid."""

    @staticmethod
    def split(response):
        for row in response:
            if row["docTypeName"] == "Возврат":
                yield "return", str(row["rrdId"]), row
            else:
                yield "sale", row["srid"], row

    @staticmethod
    def parse(kind, raw):
        if kind == "return":
            return {"sale_external_id": raw["srid"], "date": raw["saleDt"], "qty": raw["quantity"],
                    "resellable": not raw.get("isDefect", False),
                    "commission_refund": Decimal(raw["commission"]), "logistics": Decimal(raw["deliveryRub"])}
        return {"sku": str(raw["nmId"]), "date": raw["saleDt"], "qty": raw["quantity"],
                "unit_price": Decimal(raw["retailPrice"]), "commission": Decimal(raw["commission"]),
                "logistics": Decimal(raw["deliveryRub"]), "ads": Decimal(raw["adv"])}


ADAPTERS = {"ozon": Ozon, "wb": Wildberries}
LABELS = {"date": "дата", "qty": "количество", "unit_price": "цена", "commission": "комиссия",
          "logistics": "логистика", "ads": "реклама", "resellable": "годен к продаже",
          "commission_refund": "возврат комиссии"}
MONEY = {"unit_price", "commission_refund", *EXPENSE_TYPES}


def fetch(marketplace: str, run: int):
    path = ROOT / "seed" / "api" / f"{marketplace}_{min(run, 2)}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def sync(con) -> dict:
    """Одна загрузка. Повторный запуск с теми же данными ничего не меняет."""
    run = con.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] + 1
    now = datetime.now().isoformat(timespec="seconds")
    unchanged = 0
    for market, adapter in ADAPTERS.items():
        for kind, ext_id, raw in adapter.split(fetch(market, run)):
            payload = json.dumps(raw, ensure_ascii=False, sort_keys=True)
            digest = hashlib.sha256(payload.encode()).hexdigest()
            key = (market, kind, ext_id)
            last = con.execute("""SELECT payload_hash FROM raw_events
                WHERE marketplace = ? AND kind = ? AND external_id = ? ORDER BY id DESC LIMIT 1""", key).fetchone()
            if last and last["payload_hash"] == digest:
                unchanged += 1
                continue
            con.execute("""UPDATE raw_events SET status = 'superseded'
                WHERE marketplace = ? AND kind = ? AND external_id = ? AND status = 'pending'""", key)
            con.execute("""INSERT INTO raw_events(marketplace, kind, external_id, payload, payload_hash, fetched_at, status)
                VALUES (?, ?, ?, ?, ?, ?, 'pending')""", (*key, payload, digest, now))
    result = apply_pending(con)
    result["unchanged"] += unchanged
    con.execute("INSERT INTO sync_runs(finished_at, result) VALUES (?, ?)", (now, json.dumps(result, ensure_ascii=False)))
    return result


def apply_pending(con) -> dict:
    """Применить отложенные записи. Одна ошибочная запись не мешает остальным."""
    result = {"created": 0, "updated": 0, "unchanged": 0, "changes": []}
    progress = True
    while progress:  # запись может ждать другую: возврат - продажу, продажа - освободившийся остаток
        progress = False
        rows = con.execute("""SELECT * FROM raw_events WHERE status = 'pending'
            ORDER BY kind DESC, id""").fetchall()  # сначала sale, потом return
        for row in rows:
            con.execute("SAVEPOINT event")
            error = sku = None
            try:
                outcome, change = _apply(con, row)
            except BusinessError as e:
                error, sku = str(e), getattr(e, "sku", None)
            except (KeyError, TypeError, ValueError, ArithmeticError):
                error = "Не удалось разобрать ответ площадки: изменился формат"
            if error:
                con.execute("ROLLBACK TO event")
                con.execute("UPDATE raw_events SET error = ?, unknown_sku = ? WHERE id = ?", (error, sku, row["id"]))
            else:
                con.execute("UPDATE raw_events SET status = 'applied', error = NULL, unknown_sku = NULL WHERE id = ?",
                            (row["id"],))
                result[outcome] += 1
                if change:
                    result["changes"].append(change)
                progress = True
            con.execute("RELEASE event")
    return result


def _apply(con, row) -> tuple[str, str | None]:
    market, ext_id = row["marketplace"], row["external_id"]
    data = ADAPTERS[market].parse(row["kind"], json.loads(row["payload"]))
    if row["kind"] == "sale":
        return _apply_sale(con, market, ext_id, data)
    return _apply_return(con, market, ext_id, data)


def _apply_sale(con, market, ext_id, data):
    sku = data.pop("sku")
    product = con.execute("""SELECT p.id, p.name FROM listings l JOIN products p ON p.id = l.product_id
        WHERE l.marketplace = ? AND l.external_id = ?""", (market, sku)).fetchone()
    if not product:
        raise UnknownSku(sku)
    sale = con.execute("SELECT * FROM sales WHERE marketplace = ? AND external_id = ?", (market, ext_id)).fetchone()
    if not sale:
        service.add_sale(con, marketplace=market, product=product["name"], external_id=ext_id, **data)
        return "created", None

    new = _to_db(data)
    old = {**dict(sale), **{t: 0 for t in EXPENSE_TYPES},
           **dict(con.execute("SELECT type, amount FROM expenses WHERE sale_id = ?", (sale["id"],)).fetchall())}
    diff = _diff(old, new)
    if not diff:
        return "unchanged", None
    con.execute("UPDATE sales SET date = :date, qty = :qty, unit_price = :unit_price WHERE id = :id",
                {**new, "id": sale["id"]})
    con.executemany("""INSERT INTO expenses(sale_id, type, amount) VALUES (?, ?, ?)
        ON CONFLICT (sale_id, type) DO UPDATE SET amount = excluded.amount""",
        [(sale["id"], t, new[t]) for t in EXPENSE_TYPES])
    service.check_returns(con, sale["id"])
    service.rebuild_fifo(con, sale["product_id"])
    return "updated", f"Продажа {ext_id} от {ru_date(old['date'])}: {diff}"


def _apply_return(con, market, ext_id, data):
    sale_ext = data.pop("sale_external_id")
    sale = con.execute("SELECT id, product_id FROM sales WHERE marketplace = ? AND external_id = ?",
                       (market, sale_ext)).fetchone()
    if not sale:
        raise BusinessError(f"Возврат ждёт продажу {sale_ext}: она ещё не загружена")
    ret = con.execute("SELECT * FROM returns WHERE marketplace = ? AND external_id = ?", (market, ext_id)).fetchone()
    if not ret:
        service.add_return(con, sale_id=sale["id"], external_id=ext_id, **data)
        return "created", None

    new = _to_db(data)
    diff = _diff(dict(ret), new)
    if not diff:
        return "unchanged", None
    con.execute("""UPDATE returns SET date = :date, qty = :qty, resellable = :resellable,
        commission_refund = :commission_refund, logistics = :logistics WHERE id = :id""", {**new, "id": ret["id"]})
    service.check_returns(con, sale["id"])
    service.rebuild_fifo(con, sale["product_id"])
    return "updated", f"Возврат {ext_id} от {ru_date(ret['date'])}: {diff}"


def _to_db(data: dict) -> dict:
    return {k: kopecks(v) if k in MONEY else int(v) if isinstance(v, bool) else v for k, v in data.items()}


def _diff(old: dict, new: dict) -> str:
    def show(k, v):
        if k in MONEY:
            return f"{v / 100:.2f} ₽".replace(".", ",").replace(",00", "")
        if k == "resellable":
            return "да" if v else "нет"
        return ru_date(v) if k == "date" else str(v)
    return "; ".join(f"{LABELS[k]} {show(k, old[k])} → {show(k, v)}" for k, v in new.items() if old[k] != v)


def link(con, *, marketplace: str, external_id: str, product_id: int) -> dict:
    """Сопоставить карточку площадки с товаром и провести отложенные записи."""
    if marketplace not in ADAPTERS or not con.execute("SELECT 1 FROM products WHERE id = ?", (product_id,)).fetchone():
        raise BusinessError("Товар или площадка не найдены")
    if con.execute("SELECT 1 FROM listings WHERE marketplace = ? AND external_id = ?",
                   (marketplace, external_id)).fetchone():
        raise BusinessError("Эта карточка уже сопоставлена")
    con.execute("INSERT INTO listings VALUES (?, ?, ?)", (marketplace, external_id, product_id))
    return apply_pending(con)


def status(con) -> dict:
    last = con.execute("SELECT finished_at, result FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
    pending = con.execute("""SELECT r.marketplace, m.name AS marketplace_name, r.kind, r.external_id, r.error, r.unknown_sku
        FROM raw_events r JOIN marketplaces m ON m.code = r.marketplace
        WHERE r.status = 'pending' ORDER BY r.id""").fetchall()
    return {"last": last and {"finished_at": last["finished_at"], **json.loads(last["result"])},
            "pending": [dict(p) for p in pending]}
