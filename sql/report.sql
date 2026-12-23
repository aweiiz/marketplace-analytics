-- Управленческий отчёт: товар x площадка за период.
-- Продажа попадает в период по дате продажи, возврат - по дате возврата.
-- Себестоимость и расходы сворачиваются до уровня операции ДО соединения:
-- иначе продажа из двух партий с тремя расходами размножилась бы в 6 строк
-- и выручка завысилась бы в 6 раз.
WITH sale_cogs AS (
    SELECT sale_id, SUM(qty * unit_cost) AS cogs
    FROM fifo_allocations
    WHERE return_id IS NULL
    GROUP BY sale_id
),
return_cogs AS (                      -- отрицательная: товар вернулся на склад
    SELECT return_id, SUM(qty * unit_cost) AS cogs
    FROM fifo_allocations
    WHERE return_id IS NOT NULL
    GROUP BY return_id
),
sale_expenses AS (
    SELECT sale_id,
           SUM(CASE WHEN type = 'commission' THEN amount ELSE 0 END) AS commission,
           SUM(CASE WHEN type = 'logistics'  THEN amount ELSE 0 END) AS logistics,
           SUM(CASE WHEN type = 'ads'        THEN amount ELSE 0 END) AS ads
    FROM expenses
    GROUP BY sale_id
),
operations AS (
    SELECT s.date, s.product_id, s.marketplace,
           s.qty,
           s.qty * s.unit_price      AS revenue,
           COALESCE(c.cogs, 0)       AS cogs,
           COALESCE(x.commission, 0) AS commission,
           COALESCE(x.logistics, 0)  AS logistics,
           COALESCE(x.ads, 0)        AS ads
    FROM sales s
    LEFT JOIN sale_cogs c     ON c.sale_id = s.id
    LEFT JOIN sale_expenses x ON x.sale_id = s.id
    UNION ALL
    SELECT r.date, s.product_id, s.marketplace,
           -r.qty,
           -r.qty * s.unit_price,
           COALESCE(c.cogs, 0),       -- 0 у брака: его себестоимость остаётся расходом
           -r.commission_refund,
           r.logistics,
           0
    FROM returns r
    JOIN sales s            ON s.id = r.sale_id
    LEFT JOIN return_cogs c ON c.return_id = r.id
)
SELECT p.id   AS product_id,
       p.name AS product,
       m.code AS marketplace,
       m.name AS marketplace_name,
       SUM(o.qty)        AS qty,
       SUM(o.revenue)    AS revenue,
       SUM(o.cogs)       AS cogs,
       SUM(o.commission) AS commission,
       SUM(o.logistics)  AS logistics,
       SUM(o.ads)        AS ads
FROM operations o
JOIN products p     ON p.id = o.product_id
JOIN marketplaces m ON m.code = o.marketplace
WHERE (:date_from   IS NULL OR o.date >= :date_from)
  AND (:date_to     IS NULL OR o.date <= :date_to)
  AND (:product_id  IS NULL OR o.product_id  = :product_id)
  AND (:marketplace IS NULL OR o.marketplace = :marketplace)
GROUP BY p.id, p.name, m.code, m.name
ORDER BY p.name, m.name;
