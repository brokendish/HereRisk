"""Per-source tsunami index with an R-tree (Phase 4-N.4, ``hererisk-tsunami-index-v0.2``).

    python -m hererisk.tsunami build-v2 --regions <regions.json> --output-dir <dir>

One file per registered source and generation, ``<dir>/<source_id>/<generation>.sqlite``, in the common
Loader layout (``hererisk.common.loader.layout``). The rows come from the same derivation as the v0.1
index (``hererisk.tsunami.index.component_rows``): every feature of the registered ZIP, every component
classified by the shared ``validity``, geometry stored as parsed (WKB), ``A40_003`` as in the source;
nothing repaired, simplified, clipped or selected by region. Invalid components keep their validity and are
pending in the engine (their exact float64 bounding box is in ``components``).

A local verification artifact: ``publish_state: local_verification_only``. It is a new format beside the
v0.1 index; nothing reads a v0.1 file as v0.2 or the reverse (each reader checks its own format). Since
Phase 4-N.5 the Location API tsunami provider reads these files through the Regional Index Loader. A failed
build leaves every existing file untouched (temporary file, checked, then linked into place under a new
generation name).

Index references (Phase 4-N.5): which generation of each source the provider opens is never guessed from a
file name or a time. ``build-v2 --refs-out <file>`` writes the generations it has just built to an explicit
**local verification** reference file (``REFS_SCHEMA``, ``publish_state: local_verification_only``; not a
Dataset Registry entry and not a published generation). ``read_refs`` checks it; the provider then checks
every file (SHA-256, format, generation, ``status: complete``, registration) before serving.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import shapely

from hererisk.common.loader import layout
from hererisk.common.polygon import validity
from hererisk.tsunami import a40
from hererisk.tsunami.errors import TsunamiIndexError
from hererisk.tsunami.index import LIMITATIONS, _ledger_sha, component_rows
from hererisk.tsunami.registry import DEFAULT_LEDGER, load_ledger, load_tsunami_sources, registration_view

INDEX_FORMAT = "hererisk-tsunami-index-v0.2"
ATTRIBUTE_COLUMNS = ("source_id TEXT NOT NULL, file_name TEXT NOT NULL, zip_sha256 TEXT NOT NULL, member TEXT NOT NULL, "
                     "feature_index INTEGER NOT NULL, fid INTEGER NOT NULL, polygon_index INTEGER NOT NULL, kind TEXT, "
                     "prefecture_name TEXT NOT NULL, prefecture_code TEXT NOT NULL, depth_label TEXT NOT NULL")


def build_source(src: dict[str, Any], out_dir: Path, ledger: dict[str, Any], *, log=lambda m: None) -> dict[str, Any]:
    built_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    files_meta, shas = {}, []
    for f in src["files"]:
        sha = a40.sha256_file(f["path"])
        shas.append(f"{f['file_name']}:{sha}")
        files_meta[f["file_name"]] = {"sha256": sha, "ledger_entry": f["ledger_entry"],
                                      "ledger_sha256_match": _ledger_sha(ledger, f["ledger_entry"]) == sha}
    generation = layout.new_generation(built_at, [INDEX_FORMAT, src["source_id"], *shas])
    target_dir = Path(out_dir) / src["source_id"]
    target_dir.mkdir(parents=True, exist_ok=True)
    final = target_dir / f"{generation}.sqlite"
    tmp = target_dir / f".{generation}.sqlite.tmp-{os.getpid()}"
    if tmp.exists() or final.exists():
        raise TsunamiIndexError("an index file of this generation already exists")
    s_sum = {"source_id": src["source_id"], "features": 0, "components": 0, "validity": Counter(),
             "depth_labels": Counter(), "not_valid_by_depth_label": Counter(), "multipolygon_features": 0, "holes": 0}
    db = layout.create(tmp, ATTRIBUTE_COLUMNS)
    try:
        n = 0
        for f in src["files"]:
            log(f"{src['source_id']}: {f['file_name']}")
            sha = files_meta[f["file_name"]]["sha256"]
            z, m = a40.open_zip(f["path"])
            with z:
                files_meta[f["file_name"]].update(member=m["geojson"], spec_edition=a40.spec_edition(z, m))
                comps, rtree, attrs = [], [], []
                for row in component_rows(z, m, src, f, sha, s_sum):
                    (ref, sid, file_name, zsha, member, fi, fid, pi, val, detail, kind,
                     minx, miny, maxx, maxy, pname, pcode, label, wkb) = row
                    n += 1
                    comps.append((n, ref, val, detail, minx, miny, maxx, maxy,
                                  int(shapely.get_num_coordinates(shapely.from_wkb(wkb))), wkb))
                    rtree.append((n, minx, maxx, miny, maxy))
                    attrs.append((n, sid, file_name, zsha, member, fi, fid, pi, kind, pname, pcode, label))
                    if len(comps) >= 2000:
                        _flush(db, comps, rtree, attrs)
                _flush(db, comps, rtree, attrs)
        if n != s_sum["components"]:
            raise TsunamiIndexError("component rows do not match the count read")
        summary = {k: dict(v) if isinstance(v, Counter) else v for k, v in s_sum.items()}
        meta = layout.finish(db, {
            "index_format": INDEX_FORMAT, "source_id": src["source_id"], "generation": generation,
            "built_at": built_at, "registration": registration_view(src), "files": files_meta,
            "validator": validity.VALIDATOR, "limitations": LIMITATIONS, "summary": summary})
        db.close()
        layout.publish_file(tmp, final)
    except BaseException:
        db.close()
        tmp.unlink(missing_ok=True)
        raise
    return {"source_id": src["source_id"], "generation": generation, "path": str(final),
            "sha256": layout.sha256_file(final), "index_format": INDEX_FORMAT, "components": meta["components"],
            "max_wkb_bytes": meta["max_wkb_bytes"], "publish_state": meta["publish_state"], "summary": summary}


def _flush(db, comps, rtree, attrs) -> None:
    if comps:
        db.executemany("INSERT INTO components VALUES (?,?,?,?,?,?,?,?,?,?)", comps)
        db.executemany("INSERT INTO component_rtree VALUES (?,?,?,?,?)", rtree)
        db.executemany("INSERT INTO attributes VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", attrs)
        comps.clear(), rtree.clear(), attrs.clear()


def build(regions_file: Path, out_dir: Path, *, ledger_file: Path = DEFAULT_LEDGER, log=lambda m: None) -> list[dict]:
    sources = load_tsunami_sources(regions_file)
    if not sources:
        raise TsunamiIndexError("the regions file has no tsunami_sources")
    ledger = load_ledger(ledger_file)
    return [build_source(s, out_dir, ledger, log=log) for s in sources]


REFS_SCHEMA = "hererisk-tsunami-index-refs-v0.1"
REF_FIELDS = ("source_id", "generation", "path", "sha256", "index_format")
REFS_NOTE = ("local verification only: generations built here, not a Dataset Registry entry or a published "
             "generation")


def write_refs(out: Path, built: list[dict[str, Any]]) -> dict[str, Any]:
    """The explicit local verification reference file of ``built`` (``build`` output). A path under the
    file's directory is written relative to it (the directory can be mounted elsewhere)."""
    out = Path(out)
    base = out.resolve().parent
    refs = []
    for b in built:
        p = Path(b["path"]).resolve()
        refs.append({"source_id": b["source_id"], "generation": b["generation"],
                     "path": str(p.relative_to(base)) if p.is_relative_to(base) else str(p),
                     "sha256": b["sha256"], "index_format": b["index_format"]})
    doc = {"schema_version": REFS_SCHEMA, "publish_state": layout.PUBLISH_STATE, "note": REFS_NOTE, "indexes": refs}
    tmp = out.with_name(f".{out.name}.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    return doc


def read_refs(path: Path) -> list[dict[str, Any]]:
    """The references of a ``write_refs`` file: exactly the fields of the Loader's ``IndexRef`` per source,
    this format, one per source, a relative ``path`` resolved against the file's directory. Anything else
    -> TsunamiIndexError (the server does not start)."""
    path = Path(path).expanduser()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TsunamiIndexError("tsunami index references unreadable") from exc
    if not isinstance(doc, dict) or doc.get("schema_version") != REFS_SCHEMA \
            or doc.get("publish_state") != layout.PUBLISH_STATE or not isinstance(doc.get("indexes"), list):
        raise TsunamiIndexError("tsunami index references: unexpected schema or publish state")
    out, seen = [], set()
    for r in doc["indexes"]:
        if not isinstance(r, dict) or set(r) != set(REF_FIELDS) or not all(isinstance(r[k], str) and r[k] for k in REF_FIELDS):
            raise TsunamiIndexError("tsunami index references: each entry needs exactly " + ", ".join(REF_FIELDS))
        if r["index_format"] != INDEX_FORMAT:
            raise TsunamiIndexError("tsunami index references: index format not supported")
        if r["source_id"] in seen:
            raise TsunamiIndexError("tsunami index references: a source is given twice")
        seen.add(r["source_id"])
        p = Path(r["path"])
        out.append({**r, "path": p if p.is_absolute() else path.resolve().parent / p})
    return out


def read_meta(path: Path) -> dict[str, Any]:
    """The v0.2 meta (the common layout's checks, then this format). A v0.1 file is refused here."""
    try:
        meta = layout.read_meta(path)
    except layout.IndexLayoutError as exc:
        raise TsunamiIndexError("tsunami v0.2 index not usable") from exc
    if meta.get("index_format") != INDEX_FORMAT:
        raise TsunamiIndexError("tsunami index format not supported")
    return meta
