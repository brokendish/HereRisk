"""Regional Index Loader (Phase 4-N.4): per-source SQLite + R-tree indexes read point by point.

* ``layout``     the per-source index layout (source x generation, components, R-tree, attributes, meta)
* ``resources``  resource settings (``conf/common/location-resources.json`` + ``env/``) and the memory
                 budget check
* ``control``    bounded resources: slots, the transient reservation pool, the connection pool, the
                 geometry cache (pins, single-flight)
* ``loader``     ``RegionalIndexLoader`` / ``Session``: candidates of a point for ``relation.ComponentIndex``

Imports only ``hererisk.common`` (never a hazard package); the Polygon Engine does not import it. Not used
by the tsunami provider only (Phase 4-N.5); the other providers are not moved yet.
"""
