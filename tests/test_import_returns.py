"""Загрузка с площадок и возвраты. Суммы посчитаны вручную по seed/api."""
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import importer
from app.fifo import Lot, Return, Sale, allocate
from app.main import app
from tests.test_core import RUB, api, purchase, report, sale  # noqa: F401 (api - фикстура)

METRICS = ("revenue", "cogs", "expenses", "profit")


def totals(api):
    r = report(api)
    assert r["stock"]["balanced"]
    for m in (*METRICS, "qty", "commission", "logistics", "ads"):
        assert sum(o[m] for o in r["operations"]) == r["totals"][m], m
    return tuple(r["totals"][m] // RUB for m in METRICS)


def sync(api):
    r = api.post("/api/sync")
    assert r.status_code == 200, r.text
    return r.json()


def test_first_load_does_not_duplicate_known_sales(api):
    r = sync(api)
    assert (r["created"], r["updated"], r["unchanged"]) == (1, 0, 3)  # 3 продажи из задания уже есть
    assert totals(api) == (8100, 4600, 1510, 1990)
    pending = report(api)["sync"]["pending"]
    assert [(p["external_id"], p["unknown_sku"]) for p in pending] == [("WB-7002", "90055502")]


def test_backdated_change_returns_and_repeat_load(api):
    sync(api)
    r = sync(api)
    assert (r["created"], r["updated"]) == (2, 1)
    assert r["changes"] == ["Продажа OZ-0001:148201 от 05.12.2026: комиссия 300 ₽ → 360 ₽"]
    # выручка 8100-1500-1500; себестоимость 4600-1000 (годный), брак остаётся; расходы 1510+60-180+50-150+50
    assert totals(api) == (5100, 3600, 1340, 160)
    before = report(api)
    r = sync(api)
    assert (r["created"], r["updated"], r["unchanged"]) == (0, 0, 7)
    after = report(api)
    assert {**before, "sync": 0} == {**after, "sync": 0}


def test_linking_unknown_card_applies_waiting_sale(api):
    sync(api)
    b = next(p["id"] for p in report(api)["refs"]["products"] if p["name"] == "Товар Б")
    body = {"marketplace": "wb", "external_id": "90055502", "product_id": b}
    assert api.post("/api/listings", json=body).status_code == 201
    assert totals(api) == (9400, 5200, 1710, 2490)  # + 1300 - 600 - 200
    assert report(api)["sync"]["pending"] == []
    assert api.post("/api/listings", json=body).status_code == 409


def test_imported_sale_without_stock_waits_for_purchase(api):
    assert sale(api, "2026-12-08", "Товар Б", 3, 1200).status_code == 201  # склад пуст
    sync(api)
    waiting = [p for p in report(api)["sync"]["pending"] if "Не хватает" in p["error"]]
    assert [p["external_id"] for p in waiting] == ["OZ-0003:148202"]
    assert purchase(api, "2026-12-08", "Товар Б", 1, 700).status_code == 201
    assert all("Не хватает" not in p["error"] for p in report(api)["sync"]["pending"])
    totals(api)


def test_changed_api_format_is_isolated(api, monkeypatch):
    real = importer.fetch

    def broken(market, run):
        data = real(market, run)
        if market == "ozon":
            del data["postings"][2]["products"][0]["price"]
        return data
    monkeypatch.setattr(importer, "fetch", broken)
    sync(api)
    assert any("формат" in p["error"] for p in report(api)["sync"]["pending"])
    assert totals(api) == (6900, 4000, 1290, 1610)


def test_return_goes_back_to_its_lot_and_is_sold_first():
    lots = [Lot(1, "2026-01-01", 1, 800), Lot(2, "2026-01-02", 2, 1000), Lot(3, "2026-01-03", 5, 1200)]
    sales = [Sale(1, "2026-01-05", 3), Sale(2, "2026-01-08", 3)]
    rows = allocate(lots, sales, [Return(9, 1, "2026-01-06", 2)])
    assert [(a.sale_id, a.purchase_id, a.qty, a.return_id) for a in rows] == [
        (1, 1, 1, None), (1, 2, 2, None),
        (1, 2, -2, 9),
        (2, 2, 2, None), (2, 3, 1, None),
    ]


def test_return_belongs_to_its_own_period(api):
    sale_id = next(o["sale_id"] for o in report(api)["operations"] if o["date"] == "2026-12-05")
    body = {"sale_id": sale_id, "date": "2026-12-10", "qty": 1, "resellable": True, "logistics": "50"}
    assert api.post("/api/returns", json=body).status_code == 201
    assert report(api, date_to="2026-12-07")["totals"]["profit"] == 1610 * RUB
    later = report(api, date_from="2026-12-08")
    assert (later["totals"]["revenue"], later["totals"]["cogs"], later["totals"]["profit"]) == (-1500 * RUB, -1000 * RUB, -550 * RUB)
    assert later["totals"]["margin"] is None
    assert report(api, date_to="2026-12-09")["stock"]["value"] == 2800 * RUB
    assert later["stock"]["value"] == 3800 * RUB


@pytest.mark.parametrize("change", [{"qty": 3}, {"date": "2026-12-04"}, {"sale_id": 999}])
def test_impossible_return_is_rejected(api, change):
    sale_id = next(o["sale_id"] for o in report(api)["operations"] if o["date"] == "2026-12-05")
    before = report(api)
    body = {"sale_id": sale_id, "date": "2026-12-10", "qty": 1, "resellable": True, **change}
    assert api.post("/api/returns", json=body).status_code == 409
    assert report(api) == before


def test_first_version_database_is_migrated(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript((Path(__file__).parent / "schema_v0.sql").read_text(encoding="utf-8"))
    con.close()
    monkeypatch.setenv("APP_DB", str(path))
    for _ in range(2):  # второй запуск не должен мигрировать повторно
        with TestClient(app) as client:
            assert totals(client) == (4500, 2300, 550, 1650)
    with TestClient(app) as client:
        r = sync(client)
        assert r["unchanged"] == 1  # продажа из задания узнана, а не задвоена
