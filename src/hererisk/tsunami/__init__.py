"""Tsunami inundation data (Phase 4-M): registration, the A40 format adapter, the local search index and
its independent check against the GML of the same ZIP.

The Location API ``hazards.tsunami`` section is served by ``hererisk.location.tsunami_provider`` (Phase 4-N.5:
through the common Location Resolver / Source Resolver / Regional Index Loader) from the per-source v0.2
indexes built here (``python -m hererisk.tsunami build-v2 --refs-out``), only when started with
``--tsunami-index-refs``. The v0.1 whole-file index (``build``) and ``reference_v01`` remain for the
independent check and comparisons only.
Validity and the point relation come from the shared Polygon Engine (``hererisk.common.polygon``).
Local verification only: nothing here is a publication, and the usage terms are not approved.
"""
