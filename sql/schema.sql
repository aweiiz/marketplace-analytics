-- Схема прототипа. Деньги хранятся целым числом копеек, даты - ISO-строкой.
CREATE TABLE IF NOT EXISTS products (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS marketplaces (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

-- Один товар, разные идентификаторы на площадках.
CREATE TABLE IF NOT EXISTS listings (
    marketplace TEXT    NOT NULL REFERENCES marketplaces(code),
    external_id TEXT    NOT NULL,
    product_id  INTEGER NOT NULL REFERENCES products(id),
    PRIMARY KEY (marketplace, external_id)
);

-- Одна строка = одна партия с собственной ценой закупки.
CREATE TABLE IF NOT EXISTS purchases (
    id         INTEGER PRIMARY KEY,
    date       TEXT    NOT NULL,
    product_id INTEGER NOT NULL REFERENCES products(id),
    qty        INTEGER NOT NULL CHECK (qty > 0),
    unit_cost  INTEGER NOT NULL CHECK (unit_cost > 0)
);
CREATE INDEX IF NOT EXISTS ix_purchases_product_date ON purchases(product_id, date, id);

CREATE TABLE IF NOT EXISTS sales (
    id          INTEGER PRIMARY KEY,
    date        TEXT    NOT NULL,
    marketplace TEXT    NOT NULL REFERENCES marketplaces(code),
    product_id  INTEGER NOT NULL REFERENCES products(id),
    qty         INTEGER NOT NULL CHECK (qty > 0),
    unit_price  INTEGER NOT NULL CHECK (unit_price > 0),
    external_id TEXT                      -- номер на площадке; NULL у ручного ввода
);
-- Защита от дублей: одна операция площадки = одна строка.
CREATE UNIQUE INDEX IF NOT EXISTS ux_sales_external ON sales(marketplace, external_id);
CREATE INDEX IF NOT EXISTS ix_sales_date ON sales(date);
CREATE INDEX IF NOT EXISTS ix_sales_product_date ON sales(product_id, date, id);

-- Новый вид расхода добавляется строкой, а не колонкой.
CREATE TABLE IF NOT EXISTS expenses (
    id      INTEGER PRIMARY KEY,
    sale_id INTEGER NOT NULL REFERENCES sales(id),
    type    TEXT    NOT NULL CHECK (type IN ('commission', 'logistics', 'ads')),
    amount  INTEGER NOT NULL CHECK (amount >= 0),
    UNIQUE (sale_id, type)
);

-- Возврат относится к своей дате, а не к дате продажи.
CREATE TABLE IF NOT EXISTS returns (
    id                INTEGER PRIMARY KEY,
    sale_id           INTEGER NOT NULL REFERENCES sales(id),
    date              TEXT    NOT NULL,
    qty               INTEGER NOT NULL CHECK (qty > 0),
    resellable        INTEGER NOT NULL CHECK (resellable IN (0, 1)),  -- 0: брак, на склад не вернулся
    commission_refund INTEGER NOT NULL DEFAULT 0 CHECK (commission_refund >= 0),
    logistics         INTEGER NOT NULL DEFAULT 0 CHECK (logistics >= 0),
    marketplace       TEXT    NOT NULL REFERENCES marketplaces(code),
    external_id       TEXT,
    UNIQUE (marketplace, external_id)
);
CREATE INDEX IF NOT EXISTS ix_returns_date ON returns(date);
CREATE INDEX IF NOT EXISTS ix_returns_sale ON returns(sale_id);

-- Производная таблица: какая продажа из какой партии списала товар.
-- qty > 0 - списание, qty < 0 - годный возврат в ту же партию.
-- Целиком пересобирается из операций, вручную не правится.
CREATE TABLE IF NOT EXISTS fifo_allocations (
    sale_id     INTEGER NOT NULL REFERENCES sales(id),
    purchase_id INTEGER NOT NULL REFERENCES purchases(id),
    return_id   INTEGER REFERENCES returns(id),
    qty         INTEGER NOT NULL CHECK (qty <> 0),
    unit_cost   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_alloc_sale ON fifo_allocations(sale_id);
CREATE INDEX IF NOT EXISTS ix_alloc_return ON fifo_allocations(return_id);
CREATE INDEX IF NOT EXISTS ix_alloc_purchase ON fifo_allocations(purchase_id);

-- Ответы площадок как пришли. Новая версия операции - новая строка.
CREATE TABLE IF NOT EXISTS raw_events (
    id           INTEGER PRIMARY KEY,
    marketplace  TEXT NOT NULL REFERENCES marketplaces(code),
    kind         TEXT NOT NULL CHECK (kind IN ('sale', 'return')),
    external_id  TEXT NOT NULL,
    payload      TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    fetched_at   TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('pending', 'applied', 'superseded')),
    error        TEXT,
    unknown_sku  TEXT
);
CREATE INDEX IF NOT EXISTS ix_raw_key ON raw_events(marketplace, kind, external_id, id);

CREATE TABLE IF NOT EXISTS sync_runs (
    id          INTEGER PRIMARY KEY,
    finished_at TEXT NOT NULL,
    result      TEXT NOT NULL
);
