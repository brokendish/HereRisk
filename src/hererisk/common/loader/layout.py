"""The per-source index layout the Regional Index Loader reads (``hererisk-source-index-layout-v0.1``).

One SQLite file = one source (data set) x one generation. Polygons are never cut or copied by prefecture:
a source that crosses prefectures is one file. Tables:

* ``meta``             JSON values: ``layout``, ``index_format`` (the hazard's own format name, e.g.
                       ``hererisk-tsunami-index-v0.2``), ``source_id``, ``generation``, ``generation_kind``
                       (``local_build``), ``publish_state`` (``local_verification_only``: nothing here says
                       a generation is published or approved), ``built_at``, ``components``,
                       ``max_wkb_bytes``, ``max_vertices``, ``wkb_bytes_total``, ``status`` (``complete``
                       last), plus the hazard's own provenance (source files, SHA-256, registration ...)
* ``components``       one row per component polygon: ``id`` (R-tree key), ``feature_ref`` (the hazard's
                       stable reference), ``validity`` / ``detail`` (``hererisk.common.polygon.validity``),
                       the exact float64 bounding box, ``vertices`` and the geometry as parsed (WKB). Nothing
                       is repaired, simplified or clipped
* ``component_rtree``  SQLite R-tree on the bounding boxes. Its 32-bit floats are rounded outwards, so a
                       box query never misses a component; it is a candidate filter, never a relation
* ``attributes``       ``id`` (= ``components.id``) and the hazard's own columns, opaque to the Loader

Builders write a temporary file, check it (``check_new_index``) and rename it into place (``publish_file``);
an existing file is never overwritten, so a failed build leaves every older generation intact.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

LAYOUT = "hererisk-source-index-layout-v0.1"
GENERATION_KIND = "local_build"
PUBLISH_STATE = "local_verification_only"

BASE_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE components (id INTEGER PRIMARY KEY, feature_ref TEXT NOT NULL UNIQUE, validity TEXT NOT NULL,
  detail TEXT, minx REAL NOT NULL, miny REAL NOT NULL, maxx REAL NOT NULL, maxy REAL NOT NULL,
  vertices INTEGER NOT NULL, wkb BLOB NOT NULL);
CREATE VIRTUAL TABLE component_rtree USING rtree(id, minx, maxx, miny, maxy);
"""

_SOURCE = re.compile(r"[a-z0-9][a-z0-9-]{2,63}\Z")
_GENERATION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


class IndexLayoutError(ValueError):
    """The index does not follow the layout, is incomplete or does not match its reference. Fixed messages."""


@dataclass(frozen=True)
class IndexRef:
    """What the caller (Source Resolver, later the Dataset Registry) says to open: one source, one
    generation, the file and its SHA-256. The Loader opens nothing else."""
    source_id: str
    generation: str
    path: Path
    sha256: str
    index_format: str

    @property
    def key(self) -> tuple[str, str]:
        return (self.source_id, self.generation)

    def view(self) -> dict[str, Any]:
        return {"source_id": self.source_id, "generation": self.generation, "sha256": self.sha256,
                "index_format": self.index_format}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def new_generation(built_at: str, content: Iterable[str]) -> str:
    """A local build id: the build time and a digest of what it was built from (not a publish id)."""
    digest = hashlib.sha256("\n".join(content).encode()).hexdigest()[:8]
    return f"{built_at.replace('-', '').replace(':', '')}-{digest}"


def describe(path: Path) -> IndexRef:
    """The reference of a local index file (its meta and SHA-256), for local verification. It does not
    make the file a published generation."""
    meta = read_meta(path)
    return IndexRef(meta["source_id"], meta["generation"], Path(path), sha256_file(path), meta["index_format"])


def read_meta(path: Path, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    own = conn is None
    try:
        if own:
            conn = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
        try:
            meta = {k: json.loads(v) for k, v in conn.execute("SELECT key, value FROM meta")}
        finally:
            if own:
                conn.close()
    except (sqlite3.Error, ValueError) as exc:
        raise IndexLayoutError("index unreadable") from exc
    if meta.get("layout") != LAYOUT:
        raise IndexLayoutError("index layout not supported")
    if meta.get("status") != "complete":
        raise IndexLayoutError("index incomplete")
    if not isinstance(meta.get("source_id"), str) or not _SOURCE.match(meta["source_id"]) \
            or not isinstance(meta.get("generation"), str) or not _GENERATION.match(meta["generation"]):
        raise IndexLayoutError("index has no source or generation")
    for k in ("components", "max_wkb_bytes", "max_vertices"):
        if type(meta.get(k)) is not int or meta[k] < 0:
            raise IndexLayoutError("index meta incomplete")
    return meta


def create(path: Path, attribute_columns: str) -> sqlite3.Connection:
    """A new (temporary) index file with the base tables and the hazard's attribute columns."""
    db = sqlite3.connect(path)
    db.executescript(BASE_SCHEMA + f"CREATE TABLE attributes (id INTEGER PRIMARY KEY, {attribute_columns});")
    return db


def finish(db: sqlite3.Connection, meta: dict[str, Any]) -> dict[str, Any]:
    """Checks the written tables, adds the layout's meta and ``status: complete`` last, commits."""
    n, max_wkb, max_v, total = db.execute(
        "SELECT count(*), coalesce(max(length(wkb)), 0), coalesce(max(vertices), 0), coalesce(sum(length(wkb)), 0) "
        "FROM components").fetchone()
    if db.execute("SELECT count(*) FROM component_rtree").fetchone()[0] != n \
            or db.execute("SELECT count(*) FROM attributes").fetchone()[0] != n \
            or db.execute("SELECT count(*) FROM components c LEFT JOIN component_rtree r ON r.id = c.id "
                          "WHERE r.id IS NULL").fetchone()[0] \
            or db.execute("SELECT count(*) FROM components c LEFT JOIN attributes a ON a.id = c.id "
                          "WHERE a.id IS NULL").fetchone()[0]:
        raise IndexLayoutError("R-tree or attribute rows do not match the components")
    # the R-tree box must hold the exact box (outward rounding): checked on every row, never assumed
    if db.execute("SELECT count(*) FROM components c JOIN component_rtree r ON r.id = c.id "
                  "WHERE r.minx > c.minx OR r.maxx < c.maxx OR r.miny > c.miny OR r.maxy < c.maxy").fetchone()[0]:
        raise IndexLayoutError("an R-tree box does not hold its component's exact box")
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise IndexLayoutError("index file check failed")
    if not _SOURCE.match(meta.get("source_id", "")) or not _GENERATION.match(meta.get("generation", "")):
        raise IndexLayoutError("index has no source or generation")
    full = {**meta, "layout": LAYOUT, "generation_kind": GENERATION_KIND, "publish_state": PUBLISH_STATE,
            "components": n, "max_wkb_bytes": max_wkb, "max_vertices": max_v, "wkb_bytes_total": total}
    full.pop("status", None)
    db.executemany("INSERT INTO meta VALUES (?, ?)", [(k, json.dumps(v, ensure_ascii=False)) for k, v in full.items()])
    db.execute("INSERT INTO meta VALUES ('status', ?)", (json.dumps("complete"),))
    db.commit()
    return full


def publish_file(tmp: Path, final: Path) -> None:
    """Rename a complete temporary index into place. Never replaces a file (an older generation stays)."""
    if final.exists():
        raise IndexLayoutError("an index file of this generation already exists")
    read_meta(tmp)
    os.link(tmp, final)          # fails if ``final`` appeared meanwhile: no silent replacement
    os.unlink(tmp)


# --- explicit local verification reference files (Phase 4-N.5 tsunami, generalised in 4-N.6) ----------------
REF_FIELDS = ("source_id", "generation", "path", "sha256", "index_format")      # = IndexRef's fields
REFS_NOTE = ("local verification only: generations built here, not a Dataset Registry entry or a published "
             "generation")


class RefsError(ValueError):
    """A reference file that is malformed or does not hold what the caller expects. Fixed messages."""


def write_refs(out: Path, built: list[dict[str, Any]], schema: str) -> dict[str, Any]:
    """The generations of ``built`` (a builder's output: the REF_FIELDS of each index) written to an explicit
    local verification reference file. A path under the file's directory is written relative to it."""
    out = Path(out)
    base = out.resolve().parent
    refs = []
    for b in built:
        p = Path(b["path"]).resolve()
        refs.append({"source_id": b["source_id"], "generation": b["generation"],
                     "path": str(p.relative_to(base)) if p.is_relative_to(base) else str(p),
                     "sha256": b["sha256"], "index_format": b["index_format"]})
    doc = {"schema_version": schema, "publish_state": PUBLISH_STATE, "note": REFS_NOTE, "indexes": refs}
    tmp = out.with_name(f".{out.name}.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    return doc


def read_refs(path: Path, schema: str, index_format: str) -> list[dict[str, Any]]:
    """The references of a ``write_refs`` file: exactly REF_FIELDS per source, ``index_format``, one per
    source, a relative ``path`` resolved against the file's directory (as a Path). Else RefsError."""
    path = Path(path).expanduser()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RefsError("index references unreadable") from exc
    if not isinstance(doc, dict) or doc.get("schema_version") != schema \
            or doc.get("publish_state") != PUBLISH_STATE or not isinstance(doc.get("indexes"), list):
        raise RefsError("index references: unexpected schema or publish state")
    out, seen = [], set()
    for r in doc["indexes"]:
        if not isinstance(r, dict) or set(r) != set(REF_FIELDS) or not all(isinstance(r[k], str) and r[k] for k in REF_FIELDS):
            raise RefsError("index references: each entry needs exactly " + ", ".join(REF_FIELDS))
        if r["index_format"] != index_format:
            raise RefsError("index references: index format not supported")
        if r["source_id"] in seen:
            raise RefsError("index references: a source is given twice")
        seen.add(r["source_id"])
        p = Path(r["path"])
        out.append({**r, "path": p if p.is_absolute() else path.resolve().parent / p})
    return out

