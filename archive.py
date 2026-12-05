from contextlib import contextmanager
from pathlib import Path
import shutil
import sqlite3
import time

GIB = 1024 ** 3


class Archive:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.clips = self.root / "clips"
        self.clips.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS clips (
                    id TEXT PRIMARY KEY, started REAL NOT NULL,
                    duration REAL NOT NULL, bytes INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS clip_date ON clips(started DESC);
                CREATE TABLE IF NOT EXISTS detections (
                    id INTEGER PRIMARY KEY, clip_id TEXT NOT NULL
                        REFERENCES clips(id) ON DELETE CASCADE,
                    offset REAL NOT NULL, observed REAL NOT NULL, confidence REAL NOT NULL,
                    x0 REAL NOT NULL, y0 REAL NOT NULL, x1 REAL NOT NULL, y1 REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS detection_clip ON detections(clip_id, offset);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.root / "events.sqlite3", timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def path(self, clip_id):
        return self.clips / f"{clip_id}.mp4"

    def publish(self, clip_id, temporary, started, duration, events):
        size = temporary.stat().st_size
        temporary.replace(self.path(clip_id))
        with self.connect() as db:
            db.execute("INSERT INTO clips VALUES (?, ?, ?, ?)",
                       (clip_id, started, duration, size))
            db.executemany("""
                INSERT INTO detections (clip_id, offset, observed, confidence, x0, y0, x1, y1)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, [(clip_id, *event) for event in events])

    def recover(self):
        with self.connect() as db:
            indexed = {row["id"] for row in db.execute("SELECT id FROM clips")}
            for clip_id in indexed:
                if not self.path(clip_id).is_file():
                    db.execute("DELETE FROM clips WHERE id = ?", (clip_id,))
        for path in self.clips.glob("*.part.mp4"):
            path.unlink()
        # Final files without a database row can result from an interrupted publish.
        # Keep them on disk for manual recovery and include them in the storage budget.

    def prune(self, config):
        cutoff = time.time() - config["retention_days"] * 86400
        limit = config["max_storage_gib"] * GIB
        minimum = config["min_free_gib"] * GIB
        total = sum(path.stat().st_size for path in self.clips.glob("*.mp4"))
        free = shutil.disk_usage(self.root).free
        with self.connect() as db:
            old = db.execute("SELECT * FROM clips ORDER BY started").fetchall()
            for row in old:
                if row["started"] >= cutoff and total <= limit and free >= minimum:
                    break
                path = self.path(row["id"])
                if path.exists():
                    total -= path.stat().st_size
                    path.unlink()
                    free = shutil.disk_usage(self.root).free
                db.execute("DELETE FROM clips WHERE id = ?", (row["id"],))
        return free >= minimum and total < limit
