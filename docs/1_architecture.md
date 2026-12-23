# Задание №1. Архитектура и структура данных

Здесь описана целевая система. Прототип реализует её часть: товары и их карточки на площадках, поступления, продажи, возвраты, расходы, FIFO, отчёт и загрузку с имитацией API (`app/importer.py`). Очередь задач, события outbox и витрины в прототипе не реализованы.

## Главная идея

Данные делятся на три слоя, и каждый следующий можно пересобрать из предыдущего:

1. **Сырые ответы** площадок. Хранятся как пришли, не меняются.
2. **Операции**: поступления, продажи, возвраты, расходы. Единый формат для всех площадок.
3. **Расчёты**: списания FIFO и витрины отчётов. Вручную не правятся.

Поэтому изменение задним числом не требует ручных корректировок: обновляется операция, расчёт повторяется.

## Схема архитектуры

```mermaid
flowchart LR
  OZ[API Ozon] --> A1[Адаптер Ozon]
  WB[API Wildberries] --> A2[Адаптер WB]
  UI1[Ручной ввод и Excel] --> OPS
  A1 --> RAW[(Сырые ответы)]
  A2 --> RAW
  RAW --> N[Нормализация и сверка]
  N --> OPS[(Операции)]
  OPS --> F[Расчёт FIFO]
  F --> M[(Списания и витрины)]
  OPS --> M
  M --> API[API системы]
  OPS --> EV[События outbox]
  API --> D[Дашборд]
  API --> AI[ИИ-ассистенты]
  EV --> X[Новые модули]
```

## Связи таблиц

```mermaid
erDiagram
  PRODUCTS ||--o{ LISTINGS : "карточки на площадках"
  MARKETPLACES ||--o{ LISTINGS : ""
  PRODUCTS ||--o{ PURCHASE_ITEMS : "партии"
  PURCHASES ||--|{ PURCHASE_ITEMS : ""
  LISTINGS ||--o{ SALES : ""
  SALES ||--o{ RETURNS : ""
  SALES |o--o{ FINANCE_OPERATIONS : "расходы и выплаты"
  SALES ||--o{ FIFO_ALLOCATIONS : "списано"
  PURCHASE_ITEMS ||--o{ FIFO_ALLOCATIONS : "из партии"
  RETURNS |o--o{ FIFO_ALLOCATIONS : "восстановлено"
  RAW_EVENTS ||--o{ SALES : "источник"
  RAW_EVENTS ||--o{ FINANCE_OPERATIONS : "источник"
```

## Структура БД (PostgreSQL)

```sql
CREATE TABLE products (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  sku text NOT NULL UNIQUE,              -- внутренний артикул
  name text NOT NULL
);
CREATE TABLE marketplaces (code text PRIMARY KEY, name text NOT NULL);

-- Один товар, разные идентификаторы на площадках
CREATE TABLE listings (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  product_id bigint NOT NULL REFERENCES products,
  marketplace text NOT NULL REFERENCES marketplaces,
  external_id text NOT NULL,             -- sku Ozon, nmId/баркод WB
  UNIQUE (marketplace, external_id)
);

CREATE TABLE purchases (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  received_at date NOT NULL, supplier text, doc_number text
);
CREATE TABLE purchase_items (            -- строка = партия FIFO
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  purchase_id bigint NOT NULL REFERENCES purchases,
  product_id bigint NOT NULL REFERENCES products,
  qty int NOT NULL CHECK (qty > 0),
  unit_cost numeric(14,2) NOT NULL CHECK (unit_cost >= 0)
);

CREATE TABLE raw_events (                -- ответы API без изменений
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  marketplace text NOT NULL REFERENCES marketplaces,
  kind text NOT NULL,                    -- sale, return, finance
  external_id text NOT NULL,
  payload jsonb NOT NULL,
  payload_hash text NOT NULL,
  fetched_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON raw_events (marketplace, kind, external_id, id DESC);

CREATE TABLE sales (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  listing_id bigint NOT NULL REFERENCES listings,
  marketplace text NOT NULL REFERENCES marketplaces,
  external_id text NOT NULL,             -- отправление + позиция / srid
  sold_at timestamptz NOT NULL,
  qty int NOT NULL CHECK (qty > 0),
  unit_price numeric(14,2) NOT NULL,
  raw_event_id bigint REFERENCES raw_events,
  UNIQUE (marketplace, external_id)      -- защита от дублей
);
CREATE TABLE returns (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  sale_id bigint NOT NULL REFERENCES sales,
  marketplace text NOT NULL REFERENCES marketplaces,
  external_id text NOT NULL,
  returned_at timestamptz NOT NULL,
  qty int NOT NULL CHECK (qty > 0),
  refund numeric(14,2) NOT NULL,
  resellable boolean NOT NULL,           -- вернулся на склад или списан
  UNIQUE (marketplace, external_id)
);

CREATE TABLE finance_operations (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  marketplace text REFERENCES marketplaces,
  external_id text NOT NULL,
  sale_id bigint REFERENCES sales,       -- NULL: общий расход, например хранение
  type text NOT NULL,                    -- commission, logistics, ads, storage, penalty
  amount numeric(14,2) NOT NULL,         -- минус расход, плюс доход
  occurred_at timestamptz NOT NULL,
  raw_event_id bigint REFERENCES raw_events,
  UNIQUE NULLS NOT DISTINCT (marketplace, type, external_id)
);

CREATE TABLE fifo_allocations (          -- производная, пересобирается
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  sale_id bigint NOT NULL REFERENCES sales,
  purchase_item_id bigint NOT NULL REFERENCES purchase_items,
  return_id bigint REFERENCES returns,   -- заполнено, если товар вернулся в партию
  qty int NOT NULL CHECK (qty <> 0),     -- плюс списание, минус возврат
  unit_cost numeric(14,2) NOT NULL
);
CREATE INDEX ON fifo_allocations (sale_id);
CREATE INDEX ON fifo_allocations (purchase_item_id);
```

## Как связаны поступление, продажа и деньги

На примере продажи Ozon от 05.12:

```
Партия 01.12 (800 ₽)   ── 1 шт. ─┐
                                 ├─► Продажа 2 × 1 500 = 3 000 ₽ ─► прибыль 650 ₽
Партия 03.12 (1 000 ₽) ── 1 шт. ─┘         ▲
                          комиссия 300, логистика 100, реклама 150
```

`fifo_allocations` хранит, сколько штук продажа взяла из каждой партии. По ней видна и себестоимость продажи, и остаток партии, и путь от показателя к документу закупки.

**Возврат** уменьшает выручку датой возврата. Годный товар возвращается по той себестоимости, по которой был списан. Брак остаётся в расходах.

## Интеграция с API

У каждой площадки свой адаптер с общим интерфейсом: `fetch_sales`, `fetch_finance`, `fetch_stocks`. Остальная система не знает о форматах Ozon и WB.

| Что | Ozon | Wildberries |
|---|---|---|
| Финансы | `/v1/finance/accrual/by-day`, `/v1/finance/accrual/postings` | `POST /api/finance/v1/sales-reports/detailed` |
| Продажи | методы отправлений FBO и FBS | отчёт продаж Statistics API, ключ `srid` |

Важно: методы из большинства старых примеров выведены из эксплуатации в 2026 году. `/v3/finance/transaction/list` у Ozon отключён, `reportDetailByPeriod` у WB объявлен к отключению с 15 июля. Перед разработкой методы и лимиты надо сверить с официальной документацией. Источники: [release notes WB](https://dev.wildberries.ru/en/release-notes?id=198), [справка о переходе Ozon](https://www.mp-index.ru/spravka/api-nachisleniy-ozon-2026) (неофициальная).

Порядок загрузки: получить страницу → сохранить сырой ответ → найти товар через `listings` → upsert операции → поставить товар в очередь на пересчёт FIFO. Незнакомый идентификатор не отбрасывается, а попадает в список «Не сопоставлено».

## Как подключать новые модули

- Модуль читает общие справочники и операции, но пишет только в свои таблицы.
- О новых данных модули узнают из событий (`sale.updated`, `stock.changed`). События пишутся в таблицу outbox той же транзакцией, что и операция, поэтому не теряются.
- Новая площадка: новый адаптер и строка в `marketplaces`.
- Новый вид расхода: новое значение `type`, без изменения таблиц.
- ИИ-ассистенты работают через API системы с правами только на чтение и берут готовые показатели, а не считают их сами.

## Обоснование решений

| Решение | Почему | Цена решения |
|---|---|---|
| Модульный монолит, а не микросервисы | одна команда и одна транзакция на операцию и пересчёт | модули масштабируются вместе |
| PostgreSQL | транзакции, `jsonb` для сырых ответов, материализованные представления | нужен сервер; в прототипе заменён на SQLite |
| Точные деньги (`numeric`, в прототипе целые копейки) | `float` даёт расхождения в копейках | преобразование на входе и выходе |
| Хранить списания FIFO | отчёт быстрый, расчёт можно показать | нужен пересчёт при изменениях |
| Пересчитывать товар целиком | просто и заведомо верно | при большой истории нужен пересчёт с даты изменения |
