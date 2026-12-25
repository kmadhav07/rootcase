-- The shop's database. Applying this file twice changes nothing.
-- Tables get their other columns together with the tests that need them.

-- One role for each service. They own nothing: they can only do what is granted below.
DO $$ BEGIN
    CREATE ROLE orders_app LOGIN;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE ROLE payments_app LOGIN;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE SCHEMA IF NOT EXISTS orders;
CREATE SCHEMA IF NOT EXISTS payments;

CREATE TABLE IF NOT EXISTS orders.orders (
    id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS payments.ledger (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now()
);

GRANT USAGE ON SCHEMA orders TO orders_app;
GRANT SELECT, INSERT, UPDATE ON orders.orders TO orders_app;

-- The ledger is proof of what was charged, so Payments may add rows but never change them.
GRANT USAGE ON SCHEMA payments TO payments_app;
GRANT SELECT, INSERT ON payments.ledger TO payments_app;
