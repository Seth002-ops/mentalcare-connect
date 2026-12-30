"""Generate an idempotent Supabase/PostgreSQL migration from backend/models.py.

Usage:
    cd backend
    python generate_schema_sql.py

The script introspects every SQLAlchemy model registered on Base.metadata and
emits one ALTER TABLE ... ADD COLUMN IF NOT EXISTS statement per table.
Primary-key columns are skipped (they are created with the table).

Run this script whenever backend/models.py changes, then execute the generated
SQL in the Supabase Dashboard -> SQL Editor.
"""
import os
import sys

# Ensure backend dir is on path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from models import Base

# Map SQLAlchemy column types to PostgreSQL types
TYPE_MAP = {
    "INTEGER": "INTEGER",
    "SMALLINT": "SMALLINT",
    "BIGINT": "BIGINT",
    "VARCHAR": "TEXT",
    "CHAR": "TEXT",
    "TEXT": "TEXT",
    "STRING": "TEXT",
    "BOOLEAN": "BOOLEAN",
    "FLOAT": "DOUBLE PRECISION",
    "REAL": "REAL",
    "NUMERIC": "NUMERIC",
    "DECIMAL": "NUMERIC",
    "DATETIME": "TIMESTAMP",
    "TIMESTAMP": "TIMESTAMPTZ",
    "DATE": "DATE",
    "TIME": "TIME",
    "JSON": "JSONB",
    "JSONB": "JSONB",
    "UUID": "UUID",
    "BLOB": "BYTEA",
    "LARGE_BINARY": "BYTEA",
}


def pg_type(col):
    tname = type(col.type).__name__.upper()
    if tname == "DATETIME":
        if getattr(col.type, "timezone", False):
            return "TIMESTAMPTZ"
        return "TIMESTAMP"
    return TYPE_MAP.get(tname, tname)


def pg_default(col):
    # server_default takes precedence (DB-side default)
    sd = col.server_default
    if sd is not None:
        try:
            arg = sd.arg
            s = str(arg)
            if "now" in s.lower() or "current_timestamp" in s.lower():
                return "DEFAULT NOW()"
            # strip func() wrapper if present
            s = s.strip()
            if s.startswith("func."):
                return None
            return f"DEFAULT {s}"
        except Exception:
            return None
    # Python-side default
    d = col.default
    if d is not None:
        try:
            arg = d.arg
            if callable(arg):
                # e.g. datetime.utcnow - cannot be a DB default; skip
                return None
            if isinstance(arg, bool):
                return f"DEFAULT {str(arg).upper()}"
            if isinstance(arg, str):
                return f"DEFAULT '{arg}'"
            if isinstance(arg, (int, float)):
                return f"DEFAULT {arg}"
            return None
        except Exception:
            return None
    return None


def generate():
    out = []
    out.append("-- ============================================================")
    out.append("-- Idempotent schema sync migration (auto-generated)")
    out.append("-- Source: backend/models.py")
    out.append("-- Target: Supabase / PostgreSQL")
    out.append("-- Run in: Supabase Dashboard -> SQL Editor")
    out.append("-- Safe to run multiple times (uses ADD COLUMN IF NOT EXISTS).")
    out.append("-- ============================================================")
    out.append("")

    for table in Base.metadata.sorted_tables:
        table_name = table.name
        col_defs = []
        for col in table.columns:
            if col.primary_key:
                continue  # PKs are created with the table
            ptype = pg_type(col)
            default = pg_default(col)
            # ADD COLUMN is safest when nullable; NOT NULL is enforced by ORM/app.
            line = f"    ADD COLUMN IF NOT EXISTS {col.name} {ptype}"
            if default:
                line += f" {default}"
            col_defs.append(line)

        if not col_defs:
            continue

        out.append(f"-- Table: {table_name}")
        out.append(f"ALTER TABLE {table_name}")
        out.append(",\n".join(col_defs) + ";")
        out.append("")

    return "\n".join(out)


if __name__ == "__main__":
    sql = generate()
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema_sync.sql")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(sql)
    print(sql)
    print(f"\n-- Written to {out_path}")
