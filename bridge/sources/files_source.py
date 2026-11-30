"""Read-only drop-folder source for CSV / JSON exports.

Use this when CMS or FunnelCloud can export a report on a schedule (most can):
point the export at a shared folder and the bridge picks up the newest file.
The bridge opens files read-only and never moves, renames or deletes them,
so the folder can also be a read-only share.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from .base import Batch, Source
from .mapping import pluck, rows_to_batch


class FilesSource(Source):
    name = "files"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.folder = Path(cfg["folder"])
        self.pattern = cfg.get("pattern", "*.csv")
        self.seen_mtime = 0.0

    async def poll(self) -> Batch:
        files = sorted(self.folder.glob(self.pattern), key=lambda p: p.stat().st_mtime)
        if not files:
            return Batch()
        newest = files[-1]
        mtime = newest.stat().st_mtime
        if mtime == self.seen_mtime and not self.cfg.get("resend_every_poll", False):
            return Batch()
        with newest.open("r", encoding=self.cfg.get("encoding", "utf-8-sig"), newline="") as f:
            text = f.read()
        self.seen_mtime = mtime
        if newest.suffix.lower() == ".json":
            rows = pluck(json.loads(text), self.cfg.get("items_path")) or []
        else:
            rows = list(csv.DictReader(io.StringIO(text), delimiter=self.cfg.get("delimiter", ",")))
        return rows_to_batch(rows, self.cfg)
