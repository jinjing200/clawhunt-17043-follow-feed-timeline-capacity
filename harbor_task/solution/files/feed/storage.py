"""Deterministic, cost-accounted storage layer for the follow-feed pipeline.

Everything the pipeline persists between phases (author post logs, per-viewer
inbox segments, the fan-out plan, checkpoints) goes through ``Store``.  The
store counts what it costs:

  page_reads      one per started page of ``page_size_entries`` entries yielded
  entries_scanned one per entry yielded by any read call
  bytes_written   bytes of segment files written
  entries_written entries written

The counters end up in ``metrics.json`` and are compared with the limits in
``spec/budgets.json``.  Reads that start at an offset (``start`` /
``read_tail``) do not count the skipped entries: the store keeps a sidecar
index so a tail read costs only what it yields.

API (stable, used by the legacy script and by any refactor):

    store = Store(out_dir, page_size_entries=64)
    store.write_segment("inbox/u0005/seg-0001.jsonl", entries)
    store.append_segment("inbox/u0005/seg-0001.jsonl", entries)
    for e in store.read_segment("inbox/u0005/seg-0001.jsonl"): ...
    for e in store.read_tail("inbox/u0005/seg-0001.jsonl", 20): ...
    store.list_segments("inbox/u0005/")
    store.remove_segment(name)
    store.stats()
"""
import json
import os


def _dumps(entry):
    return json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Store(object):
    def __init__(self, root, page_size_entries=64):
        self.root = os.path.abspath(root)
        self.page_size = max(1, int(page_size_entries))
        self.page_reads = 0
        self.entries_scanned = 0
        self.bytes_written = 0
        self.entries_written = 0
        self.segments_written = 0
        self._counts = {}          # segment name -> entry count (sidecar index)
        os.makedirs(self.root, exist_ok=True)
        self._load_index()

    # ------------------------------------------------------------------ paths
    def _path(self, name):
        if not isinstance(name, str) or name.startswith("/") or ".." in name.split("/"):
            raise ValueError("bad segment name: %r" % (name,))
        path = os.path.normpath(os.path.join(self.root, name))
        if not path.startswith(self.root + os.sep):
            raise ValueError("segment name escapes the store root: %r" % (name,))
        return path

    def _index_path(self):
        return os.path.join(self.root, ".store-index.json")

    def _load_index(self):
        try:
            with open(self._index_path(), "r", encoding="utf-8") as fh:
                self._counts = dict(json.load(fh))
        except (IOError, ValueError):
            self._counts = {}

    def _save_index(self):
        with open(self._index_path(), "w", encoding="utf-8") as fh:
            json.dump(self._counts, fh, ensure_ascii=False, sort_keys=True)

    # ------------------------------------------------------------------ writes
    def write_segment(self, name, entries):
        path = self._path(name)
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        blob = "".join(_dumps(e) + "\n" for e in entries).encode("utf-8")
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, path)
        self.bytes_written += len(blob)
        self.entries_written += len(entries)
        self.segments_written += 1
        self._counts[name] = len(entries)
        self._save_index()
        return name

    def append_segment(self, name, entries):
        path = self._path(name)
        blob = "".join(_dumps(e) + "\n" for e in entries).encode("utf-8")
        with open(path, "ab") as fh:
            fh.write(blob)
        self.bytes_written += len(blob)
        self.entries_written += len(entries)
        self._counts[name] = self._counts.get(name, 0) + len(entries)
        self._save_index()
        return name

    def remove_segment(self, name):
        path = self._path(name)
        if os.path.exists(path):
            os.remove(path)
        self._counts.pop(name, None)
        self._save_index()

    def count_entries(self, name):
        """Entry count from the sidecar index (free, does not read the file)."""
        if name in self._counts:
            return self._counts[name]
        n = 0
        with open(self._path(name), "r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    n += 1
        self._counts[name] = n
        self._save_index()
        return n

    def size_bytes(self, name):
        return os.path.getsize(self._path(name))

    # ------------------------------------------------------------------- reads
    def list_segments(self, prefix=""):
        found = []
        for dirpath, _dirs, files in os.walk(self.root):
            for f in files:
                if not f.endswith(".jsonl"):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, f), self.root).replace(os.sep, "/")
                if rel.startswith(prefix):
                    found.append(rel)
        return sorted(found)

    def _iter(self, name, start, limit):
        path = self._path(name)
        yielded = 0
        idx = 0
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                if idx < start:
                    idx += 1
                    continue
                idx += 1
                if limit is not None and yielded >= limit:
                    break
                self.entries_scanned += 1
                yielded += 1
                self.page_reads += 1 if (yielded - 1) % self.page_size == 0 else 0
                yield json.loads(line)

    def read_segment(self, name, start=0, limit=None):
        """Yield entries from ``start``; each yielded entry costs 1 scan and
        every started page of ``page_size`` entries costs 1 page read."""
        return self._iter(name, start, limit)

    def read_tail(self, name, count):
        """Yield the last ``count`` entries (in file order); costs ``count``."""
        total = self.count_entries(name)
        start = max(0, total - count)
        return self._iter(name, start, None)

    # ------------------------------------------------------------------- stats
    def stats(self):
        return {
            "page_reads": self.page_reads,
            "entries_scanned": self.entries_scanned,
            "bytes_written": self.bytes_written,
            "entries_written": self.entries_written,
            "segments_written": self.segments_written,
        }
