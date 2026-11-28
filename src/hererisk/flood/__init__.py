"""Flood inundation data (Phase 4-A): registration, the A31a format adapter and the local search index.

The Location API ``hazards.flood`` section is served by ``hererisk.location.flood_provider`` (Phase 4-N.6:
through the common Location Resolver / Source Resolver / Regional Index Loader) from the per-source v0.2
indexes built here (``python -m hererisk.flood build-v2 --refs-out``). The v0.1 index (``build``) remains for
the independent check, the diagnosis pipeline (Shadow, diagnostic API, local analysis) and ``reference_v01``. Local verification only: nothing here is a
publication, and the official data's usage terms are not approved.
"""
