-- Demo e-commerce database, deliberately seeded with problems:
--   * duplicate indexes on users(email)
--   * an unused index on orders(notes)
--   * order_items left with NO index on order_id -> seq scans
-- pg_stat_statements is enabled via postgres command flags in docker-compose.

CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

CREATE TABLE users (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email       text NOT NULL,
    name        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE products (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL,
    price_cents int  NOT NULL,
    category    text NOT NULL
);

CREATE TABLE orders (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users(id),
    status      text NOT NULL,
    notes       text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE order_items (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id    bigint NOT NULL REFERENCES orders(id),
    product_id  bigint NOT NULL REFERENCES products(id),
    quantity    int NOT NULL,
    price_cents int NOT NULL
);

-- Seed data (kept modest so docker compose up is fast; bump for stress tests)
INSERT INTO users (email, name)
SELECT 'user' || g || '@example.com', 'User ' || g
FROM generate_series(1, 20000) g;

INSERT INTO products (name, price_cents, category)
SELECT 'Product ' || g, (random() * 10000)::int + 100,
       (ARRAY['electronics','books','clothing','home'])[1 + (g % 4)]
FROM generate_series(1, 500) g;

INSERT INTO orders (user_id, status, notes)
SELECT 1 + (random() * 19999)::int,
       (ARRAY['pending','shipped','delivered','cancelled'])[1 + (g % 4)],
       CASE WHEN g % 10 = 0 THEN 'gift wrap' END
FROM generate_series(1, 200000) g;

INSERT INTO order_items (order_id, product_id, quantity, price_cents)
SELECT 1 + (random() * 199999)::int,
       1 + (random() * 499)::int,
       1 + (random() * 4)::int,
       (random() * 10000)::int + 100
FROM generate_series(1, 500000) g;

-- PROBLEM 1: duplicate indexes (same column set on users.email)
CREATE INDEX idx_users_email      ON users (email);
CREATE INDEX idx_users_email_dup  ON users (email);

-- PROBLEM 2: an index nothing will ever scan
CREATE INDEX idx_orders_notes ON orders (notes);

-- A legit index so orders looks healthy
CREATE INDEX idx_orders_user_id ON orders (user_id);

-- PROBLEM 3: order_items has NO index on order_id.
-- Generate sequential scans so pg_stat_user_tables shows the pattern:
ANALYZE;
DO $$
DECLARE i int;
BEGIN
    FOR i IN 1..60 LOOP
        PERFORM count(*) FROM order_items WHERE order_id = i * 100;
    END LOOP;
END $$;
