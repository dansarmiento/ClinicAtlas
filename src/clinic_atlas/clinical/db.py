"""Thin strictly-typed DuckDB session wrapper for Layer 2 staging and rollups."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Self, cast

import duckdb


class DuckDbSession:
    """Deterministic single-threaded UTC DuckDB connection wrapper."""

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(str(db_path))
        self._conn.execute("SET threads = 1")
        self._conn.execute("SET preserve_insertion_order = true")
        self._conn.execute("SET TimeZone = 'UTC'")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying DuckDB connection."""
        self._conn.close()

    def execute(self, sql: str, params: Sequence[object] | None = None) -> None:
        """Execute a SQL statement with optional bound parameters."""
        if params is None:
            self._conn.execute(sql)
        else:
            self._conn.execute(sql, list(params))

    def executemany(self, sql: str, param_rows: Sequence[Sequence[object]]) -> None:
        """Execute a parameterized SQL statement across multiple rows."""
        self._conn.executemany(sql, [list(row) for row in param_rows])

    def fetchall(
        self,
        sql: str,
        params: Sequence[object] | None = None,
    ) -> list[tuple[object, ...]]:
        """Execute a query and return all rows as typed object tuples."""
        cursor = (
            self._conn.execute(sql) if params is None else self._conn.execute(sql, list(params))
        )
        raw_rows = cast(list[tuple[object, ...]], cursor.fetchall())
        return [tuple(row) for row in raw_rows]

    def iter_batches(
        self,
        sql: str,
        params: Sequence[object] | None = None,
        *,
        batch_size: int = 50_000,
    ) -> Iterator[list[tuple[object, ...]]]:
        """Execute a query and stream row batches deterministically without full materialization."""
        if isinstance(batch_size, bool) or batch_size < 1:
            raise ValueError(f"batch_size must be >= 1, got {batch_size!r}.")
        cursor = (
            self._conn.execute(sql) if params is None else self._conn.execute(sql, list(params))
        )
        while True:
            chunk = cast(list[tuple[object, ...]], cursor.fetchmany(batch_size))
            if not chunk:
                break
            yield [tuple(row) for row in chunk]

    def fetchone(
        self,
        sql: str,
        params: Sequence[object] | None = None,
    ) -> tuple[object, ...] | None:
        """Execute a query and return the first row or None."""
        cursor = (
            self._conn.execute(sql) if params is None else self._conn.execute(sql, list(params))
        )
        raw_row = cast(tuple[object, ...] | None, cursor.fetchone())
        return None if raw_row is None else tuple(raw_row)

    def fetch_int(self, sql: str, params: Sequence[object] | None = None) -> int:
        """Execute a scalar integer query and return an int."""
        row = self.fetchone(sql, params)
        if row is None or not row:
            raise RuntimeError(f"Scalar integer query returned no rows: {sql}")
        value = row[0]
        if isinstance(value, bool) or not isinstance(value, int):
            raise RuntimeError(f"Expected integer scalar from query, got {type(value).__name__}.")
        return value

    def table_columns(self, table_name: str) -> tuple[str, ...]:
        """Return ordered column names for a staged DuckDB table."""
        rows = self.fetchall(f"PRAGMA table_info('{table_name}')")
        cols: list[str] = []
        for row in rows:
            name = row[1]
            if not isinstance(name, str):
                raise RuntimeError(f"Unexpected column metadata name type: {type(name).__name__}")
            cols.append(name)
        return tuple(cols)
