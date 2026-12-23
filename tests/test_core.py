import pytest
from fastapi.testclient import TestClient

from app.main import app

RUB = 100  # API отдаёт копейки


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB", str(tmp_path / "test.db"))
    with TestClient(app) as client:
        yield client


def report(api, **params):
    r = api.get("/api/report", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def purchase(api, date, product, qty, cost):
    return api.post("/api/purchases", json={"date": date, "product": product, "qty": qty, "unit_cost": cost})


def sale(api, date, product, qty, price, marketplace="ozon", **costs):
    return api.post("/api/sales", json={"date": date, "product": product, "qty": qty, "unit_price": price,
                                        "marketplace": marketplace, **costs})


def test_reference_numbers_from_the_assignment(api):
    """Эталон посчитан вручную по таблицам задания."""
    r = report(api)
    got = {(c["product"], c["marketplace"]): (c["revenue"], c["cogs"], c["expenses"], c["profit"]) for c in r["cells"]}
    assert got == {
        ("Товар А", "ozon"): (3000 * RUB, 1800 * RUB, 550 * RUB, 650 * RUB),  # себестоимость 1x800 + 1x1000
        ("Товар А", "wb"): (1500 * RUB, 1000 * RUB, 300 * RUB, 200 * RUB),
        ("Товар Б", "ozon"): (2400 * RUB, 1200 * RUB, 440 * RUB, 760 * RUB),
    }
    t = r["totals"]
    assert (t["revenue"], t["cogs"], t["expenses"], t["profit"]) == (6900 * RUB, 4000 * RUB, 1290 * RUB, 1610 * RUB)
    assert t["margin"] == pytest.approx(1610 / 6900)
    assert (r["stock"]["qty"], r["stock"]["value"]) == (4, 2800 * RUB)


def test_backdated_purchase_recalculates_later_sales(api):
    assert purchase(api, "2026-11-30", "Товар А", 2, 500).status_code == 201
    r = report(api)
    cogs = {(c["product"], c["marketplace"]): c["cogs"] for c in r["cells"]}
    assert cogs[("Товар А", "ozon")] == 1000 * RUB  # 2x500 вместо 800 + 1000
    assert cogs[("Товар А", "wb")] == 800 * RUB
    assert cogs[("Товар Б", "ozon")] == 1200 * RUB  # другой товар не затронут
    assert r["stock"]["balanced"]


def test_oversell_is_rejected_and_nothing_is_saved(api):
    before = report(api)
    r = sale(api, "2026-12-08", "Товар А", 2, 1500)  # на складе 1 шт.
    assert r.status_code == 409 and "Не хватает" in r.json()["detail"]
    assert report(api) == before


def test_sale_cannot_use_stock_that_arrives_later(api):
    assert sale(api, "2026-12-03", "Товар Б", 1, 1200).status_code == 409  # поступил 04.12
    # Продажа задним числом сама обеспечена, но оставляет без товара более позднюю.
    assert sale(api, "2026-12-04", "Товар А", 2, 1500).status_code == 409


def test_period_filters_sales_and_shows_stock_at_period_end(api):
    r = report(api, date_from="2026-12-05", date_to="2026-12-05")
    assert r["totals"]["revenue"] == 3000 * RUB
    assert r["totals"]["profit"] == 650 * RUB
    assert r["stock"]["value"] == (2 * 1000 + 5 * 600) * RUB  # до продаж 06.12 и 07.12
    assert r["stock"]["balanced"]


def test_details_add_up_to_totals_after_new_operations(api):
    assert purchase(api, "2026-12-08", "Товар В", 3, "333.33").status_code == 201
    assert sale(api, "2026-12-09", "Товар В", 2, "499.99", "wb", commission="50.55", ads="700").status_code == 201
    r = report(api)
    for metric in ("revenue", "cogs", "commission", "logistics", "ads", "expenses", "profit"):
        for level in ("operations", "cells", "products", "marketplaces"):
            assert sum(x[metric] for x in r[level]) == r["totals"][metric], (level, metric)
    v = next(p for p in r["products"] if p["product"] == "Товар В")
    assert v["profit"] == 99998 - 66666 - 75055  # убыток, до копейки
    assert r["stock"]["balanced"]
