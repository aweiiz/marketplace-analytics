-- База первой версии прототипа с одной продажей из задания и одной ручной.
CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE marketplaces (code TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE purchases (id INTEGER PRIMARY KEY, date TEXT NOT NULL, product_id INTEGER NOT NULL REFERENCES products(id), qty INTEGER NOT NULL, unit_cost INTEGER NOT NULL);
CREATE TABLE sales (id INTEGER PRIMARY KEY, date TEXT NOT NULL, marketplace TEXT NOT NULL REFERENCES marketplaces(code), product_id INTEGER NOT NULL REFERENCES products(id), qty INTEGER NOT NULL, unit_price INTEGER NOT NULL);
CREATE TABLE expenses (id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL REFERENCES sales(id), type TEXT NOT NULL, amount INTEGER NOT NULL, UNIQUE (sale_id, type));
CREATE TABLE fifo_allocations (sale_id INTEGER NOT NULL REFERENCES sales(id), purchase_id INTEGER NOT NULL REFERENCES purchases(id), qty INTEGER NOT NULL, unit_cost INTEGER NOT NULL, PRIMARY KEY (sale_id, purchase_id));
INSERT INTO marketplaces VALUES ('ozon', 'Ozon'), ('wb', 'Wildberries');
INSERT INTO products VALUES (1, 'Товар А'), (2, 'Мой товар');
INSERT INTO purchases VALUES (1, '2026-12-01', 1, 1, 80000), (2, '2026-12-03', 1, 3, 100000), (3, '2026-12-01', 2, 1, 50000);
INSERT INTO sales VALUES (1, '2026-12-05', 'ozon', 1, 2, 150000), (2, '2026-12-05', 'wb', 2, 1, 150000);
INSERT INTO expenses VALUES (1, 1, 'commission', 30000), (2, 1, 'logistics', 10000), (3, 1, 'ads', 15000);
INSERT INTO fifo_allocations VALUES (1, 1, 1, 80000), (1, 2, 1, 100000), (2, 3, 1, 50000);
