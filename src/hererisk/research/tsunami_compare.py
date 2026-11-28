"""Phase 4-N.5 entry point kept for its records: ``hererisk.research.hazard_compare`` with ``--hazard tsunami``
(generalised in Phase 4-N.6). The ``api`` mode now takes ``--flood-index-refs`` / ``--tsunami-index-refs``."""

from __future__ import annotations

import sys

from hererisk.research.hazard_compare import main as _main


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--hazard" not in argv:
        argv[1 if argv[:1] == ["api"] else 0:1 if argv[:1] == ["api"] else 0] = ["--hazard", "tsunami"]
    return _main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
