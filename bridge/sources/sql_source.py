"""Read-only SQL source via ODBC (e.g. a CMS database on SQL Server).

Three layers of protection:
  1. Ask your DBA for a login that only has SELECT on a few views made for
     this purpose (e.g. dbo.vw_plantmap_machines). This is the real guarantee.
  2. The ODBC connection is opened with readonly=True.
  3. The bridge refuses any query that is not a single SELECT / WITH statement.
"""
from __future__ import annotations

import asyncio
import os
import re

from .base import Batch, Source
from .mapping import rows_to_batch

_FORBIDDEN = re.compile(r"\b(insert|update|delete|merge|drop|alter|create|truncate|exec|execute|grant|revoke|into)\b", re.I)


def check_query(q: str) -> str:
    s = q.strip().rstrip(";").strip()
    if ";" in s:
        raise ValueError("Only one statement allowed")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise ValueError("Query must start with SELECT or WITH")
    if _FORBIDDEN.search(s):
        raise ValueError("Query contains a write keyword")
    return s


class SqlSource(Source):
    name = "sql"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.query = check_query(cfg["query"])
        self.conn = None

    def _run(self):
        import pyodbc  # optional dependency: pip install pyodbc

        if self.conn is None:
            self.conn = pyodbc.connect(os.environ[self.cfg["connection_env"]], readonly=True, timeout=10)
        cur = self.conn.cursor()
        cur.execute(self.query)
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchmany(self.cfg.get("max_rows", 20000))]
        cur.close()
        return rows

    async def poll(self) -> Batch:
        try:
            rows = await asyncio.to_thread(self._run)
        except Exception:
            await self.close()
            raise
        return rows_to_batch(rows, self.cfg)

    async def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:
                pass
        self.conn = None
