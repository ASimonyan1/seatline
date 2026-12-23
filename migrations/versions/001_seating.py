"""A single performance, 60 seats and an append-only record of requested groups."""

from alembic import op

revision = "001"
down_revision = None


def upgrade():
    op.execute("""
        CREATE TABLE holds (
            id uuid PRIMARY KEY,
            request_key uuid NOT NULL UNIQUE,
            seats text[] NOT NULL CHECK (cardinality(seats) BETWEEN 1 AND 6),
            total integer NOT NULL CHECK (total > 0),
            expires_at timestamptz NOT NULL,
            status text NOT NULL CHECK (status IN ('held', 'confirmed', 'cancelled'))
        )
    """)
    op.execute("""
        CREATE TABLE seats (
            id text PRIMARY KEY,
            price integer NOT NULL CHECK (price > 0),
            hold_id uuid REFERENCES holds(id)
        )
    """)
    op.execute("""
        INSERT INTO seats(id, price)
        SELECT chr(65 + r) || n::text, 3200 - 800 * (r / 2)
        FROM generate_series(0, 5) r CROSS JOIN generate_series(1, 10) n
    """)
    op.execute("""
        CREATE TABLE performance (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            starts_at timestamptz NOT NULL
        )
    """)
    op.execute("""
        INSERT INTO performance(starts_at)
        VALUES (((now() AT TIME ZONE 'Europe/Moscow')::date + 30 + time '20:00')
                AT TIME ZONE 'Europe/Moscow')
    """)


def downgrade():
    op.drop_table("seats")
    op.drop_table("holds")
    op.drop_table("performance")
