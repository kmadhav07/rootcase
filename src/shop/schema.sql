-- The shop's database. Applying this file twice changes nothing.
-- Tables get their other columns together with the tests that need them.

-- One role for each service. They own nothing: they can only do what is granted below.
-- unique_violation: another database on this server is creating the same role right now.
DO $$ BEGIN
    CREATE ROLE orders_app LOGIN;
EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;
END $$;

DO $$ BEGIN
    CREATE ROLE payments_app LOGIN;
EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;
END $$;

CREATE SCHEMA IF NOT EXISTS orders;
CREATE SCHEMA IF NOT EXISTS payments;

-- "pending" means the outcome of the payment is not known yet. "failed" means that
-- Payments refused for a technical reason, so it is certain that nothing was charged.
CREATE TABLE IF NOT EXISTS orders.orders (
    id uuid PRIMARY KEY,
    customer_id text NOT NULL,
    checkout_key text NOT NULL,
    fingerprint text NOT NULL, -- Tells a repeat from a different request with the same key.
    payment_operation_id uuid NOT NULL UNIQUE,
    amount_minor bigint NOT NULL CHECK (amount_minor > 0),
    currency text NOT NULL CHECK (currency IN ('INR', 'USD')),
    state text NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'confirmed', 'declined', 'failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (customer_id, checkout_key)
);

-- Each state an order was in, and since when. Impact is counted as it was at a cutoff.
CREATE TABLE IF NOT EXISTS orders.history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id uuid NOT NULL REFERENCES orders.orders,
    state text NOT NULL,
    -- Not now(): that is when the transaction began, and it may have waited since.
    since timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (order_id, state)
);

-- The database keeps the history, so no code can change a state and forget it. It runs
-- with the owner's rights, because Orders itself may not write here.
CREATE OR REPLACE FUNCTION orders.remember_state() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$ BEGIN
    INSERT INTO orders.history (order_id, state) VALUES (NEW.id, NEW.state);
    RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER first_state
    AFTER INSERT ON orders.orders
    FOR EACH ROW EXECUTE FUNCTION orders.remember_state();
CREATE OR REPLACE TRIGGER next_state
    AFTER UPDATE ON orders.orders
    FOR EACH ROW WHEN (OLD.state IS DISTINCT FROM NEW.state)
    EXECUTE FUNCTION orders.remember_state();

-- What was asked and what came of it. "requested" without an outcome means pending.
CREATE TABLE IF NOT EXISTS payments.events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation_id uuid NOT NULL,
    order_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('requested', 'charged', 'declined', 'refused')),
    amount_minor bigint NOT NULL CHECK (amount_minor > 0),
    currency text NOT NULL CHECK (currency IN ('INR', 'USD')),
    card text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- One request and one outcome for each operation, however many callers arrive at once.
CREATE UNIQUE INDEX IF NOT EXISTS one_request
    ON payments.events (operation_id) WHERE kind = 'requested';
CREATE UNIQUE INDEX IF NOT EXISTS one_outcome
    ON payments.events (operation_id) WHERE kind <> 'requested';

-- The provider's own record of money taken, used later to check everybody else.
-- Whole minor units: 49900 INR is 499 rupees.
CREATE TABLE IF NOT EXISTS payments.ledger (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation_id uuid NOT NULL UNIQUE,
    order_id uuid NOT NULL, -- Not unique: two charges for one order must show up here.
    amount_minor bigint NOT NULL CHECK (amount_minor > 0),
    currency text NOT NULL CHECK (currency IN ('INR', 'USD')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE OR REPLACE FUNCTION public.refuse_change() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
    RAISE EXCEPTION '%.% is append-only', TG_TABLE_SCHEMA, TG_TABLE_NAME;
END $$;

CREATE OR REPLACE TRIGGER append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON orders.history
    FOR EACH STATEMENT EXECUTE FUNCTION public.refuse_change();

CREATE OR REPLACE TRIGGER append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON payments.events
    FOR EACH STATEMENT EXECUTE FUNCTION public.refuse_change();
CREATE OR REPLACE TRIGGER append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON payments.ledger
    FOR EACH STATEMENT EXECUTE FUNCTION public.refuse_change();

GRANT USAGE ON SCHEMA orders TO orders_app;
GRANT SELECT, INSERT, UPDATE ON orders.orders TO orders_app;
GRANT SELECT ON orders.history TO orders_app;

-- Payments may add rows but never change them. The triggers above stop everyone else.
GRANT USAGE ON SCHEMA payments TO payments_app;
GRANT SELECT, INSERT ON payments.events, payments.ledger TO payments_app;
