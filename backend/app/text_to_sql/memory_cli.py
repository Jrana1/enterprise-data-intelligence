"""Operator CLI for the SQL agent memory: train from the catalogs and review pending queries.

Usage (from backend/; needs the Search admin key or Search Index Data Contributor):
    python -m app.text_to_sql.memory_cli train [--recreate]
    python -m app.text_to_sql.memory_cli pending [--department SALES]
    python -m app.text_to_sql.memory_cli show <id>
    python -m app.text_to_sql.memory_cli approve <id> [<id> ...]
    python -m app.text_to_sql.memory_cli reject <id> [<id> ...]

``train`` uploads every catalog item (DDL, documentation, reviewed examples) and deletes catalog
items that no longer exist. Approving a pending query makes it retrievable as an example for
callers with the item's permission; check the SQL and the question before approving.
"""

import argparse
import asyncio
import logging
import sys
from dataclasses import replace

from app.config import Settings, get_settings
from app.rag.embeddings.factory import build_embeddings
from app.security.permissions import Department
from app.text_to_sql.catalog import default_catalogs
from app.text_to_sql.memory import SqlMemoryStore
from app.text_to_sql.training import (
    MemorySource,
    MemoryStatus,
    TrainingError,
    catalog_items,
    required_permission_for_sql,
)


async def run(args: argparse.Namespace, settings: Settings) -> int:
    embedder = build_embeddings(settings.embedding_model)
    store = SqlMemoryStore(settings.search, settings.text_to_sql, embedder)
    catalogs = default_catalogs()
    try:
        if args.command == "train":
            items = [i for c in catalogs.values() for i in catalog_items(c)]
            await store.ensure_index(embedder.dimensions, recreate=args.recreate)
            stale = set(await store.ids_by_source(MemorySource.CATALOG)) - {i.id for i in items}
            uploaded = await store.upsert(items)
            await store.delete(sorted(stale))
            print(f"{uploaded} catalog items uploaded, {len(stale)} stale items deleted")
        elif args.command == "pending":
            department = Department(args.department) if args.department else None
            for item in await store.list_by_status(MemoryStatus.PENDING, department):
                print(
                    f"{item.id}  [{item.department.value} / {item.required_permission.value}]  "
                    f"{item.title}"
                )
        elif args.command == "show":
            found = await store.get(args.ids[0])
            if found is None:
                print("not found", file=sys.stderr)
                return 1
            print(
                f"{found.kind.value} {found.status.value} {found.department.value} "
                f"{found.required_permission.value} tables={','.join(found.tables)}"
            )
            print(f"Question: {found.content}\nSQL:\n{found.sql}")
        else:
            status = MemoryStatus.APPROVED if args.command == "approve" else MemoryStatus.REJECTED
            for item_id in args.ids:
                saved = await store.get(item_id)
                if saved is None or saved.source is not MemorySource.USER:
                    print(f"skip {item_id}: not a saved user query", file=sys.stderr)
                    continue
                if status is MemoryStatus.APPROVED:
                    # Re-check with today's catalogs: the stored permission must still be right.
                    try:
                        permission, tables = required_permission_for_sql(
                            saved.sql, catalogs[saved.department]
                        )
                    except TrainingError as exc:
                        print(f"skip {item_id}: no longer valid ({exc})", file=sys.stderr)
                        continue
                    if (permission, tables) != (saved.required_permission, saved.tables):
                        await store.upsert(
                            [replace(saved, required_permission=permission, tables=tables)]
                        )
                    print(f"{item_id}: needs {permission.value}; reads {', '.join(tables)}")
                await store.set_status(item_id, status)
                print(f"{item_id}: {status.value}")
    finally:
        await store.close()
        await embedder.aclose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    train = commands.add_parser("train", help="Upload catalog items")
    train.add_argument("--recreate", action="store_true", help="Delete and recreate the index")
    pending = commands.add_parser("pending", help="List pending user queries")
    pending.add_argument("--department", choices=[d.value for d in Department])
    for name in ("show", "approve", "reject"):
        command = commands.add_parser(name)
        command.add_argument("ids", nargs="+" if name != "show" else 1)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    return asyncio.run(run(args, get_settings()))


if __name__ == "__main__":
    raise SystemExit(main())
