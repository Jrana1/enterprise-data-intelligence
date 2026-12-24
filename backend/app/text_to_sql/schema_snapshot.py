"""Regenerate ``catalogs/schema_snapshot.json``: every real column of every catalog table.

The validator resolves column names against these complete column lists, exactly as SQL Server
does, so a hidden column can never be mistaken for a column of another (derived) source.
Run after changing catalogs or the database schema (needs EDI_DATABASE__MSSQL_DSN):

    python -m app.text_to_sql.schema_snapshot
"""

import json
import sys

from sqlalchemy import create_engine, text

from app.config import get_settings
from app.security.permissions import Department
from app.text_to_sql.catalog import CATALOG_DIR, SCHEMA_SNAPSHOT, load_catalog

_COMMENT = (
    "All real columns of the catalog tables, generated from INFORMATION_SCHEMA by "
    "python -m app.text_to_sql.schema_snapshot. The SQL validator resolves column names against "
    "these lists; regenerate when catalogs or the database schema change."
)


def main() -> int:
    dsn = get_settings().database.mssql_dsn
    if dsn is None:
        print("EDI_DATABASE__MSSQL_DSN is not set", file=sys.stderr)
        return 2
    tables = sorted({t.lower() for d in Department for t in load_catalog(d, CATALOG_DIR).tables})
    query = text(
        "SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
        "ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION"
    )
    snapshot: dict[str, list[str]] = {}
    engine = create_engine(dsn.get_secret_value())
    try:
        with engine.connect() as connection:
            for schema, table, column in connection.execute(query):
                key = f"{schema}.{table}".lower()
                if key in tables:
                    snapshot.setdefault(key, []).append(str(column))
    finally:
        engine.dispose()
    missing = [t for t in tables if t not in snapshot]
    if missing:
        print(f"catalog tables not found in the database: {missing}", file=sys.stderr)
        return 1
    SCHEMA_SNAPSHOT.write_text(
        json.dumps({"_comment": _COMMENT, "tables": snapshot}, indent=1) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"{len(snapshot)} tables written to {SCHEMA_SNAPSHOT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
