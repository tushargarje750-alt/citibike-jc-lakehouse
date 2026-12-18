"""Save a copy of the gold tables the API serves, so it keeps working without Snowflake.

    cd api && python -m app.export_snapshot

Reads with the same read-only API user (the API_SNOWFLAKE_* settings) and writes
api/snapshot/<table>.csv plus manifest.json (when it was exported, from where, how many rows).
The files are small (well under 1 MB) and are committed to the repo.
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .sources import SNAPSHOT_DIR, TABLES, SnowflakeSource


def export(source, folder: Path = SNAPSHOT_DIR) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    rows_per_table = {}
    for table, columns in TABLES.items():
        rows = source.query(f"select {', '.join(columns)} from {{{table}}} order by {columns[0]}")
        with open(folder / f"{table}.csv", "w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({c: ("" if row[c] is None else row[c]) for c in columns})
        rows_per_table[table] = len(rows)
    manifest = {
        "exported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "exported_from": source.describe(),
        "rows": rows_per_table,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> int:
    source = SnowflakeSource()
    try:
        manifest = export(source)
    finally:
        source.close()
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
