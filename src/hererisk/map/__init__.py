"""Map display API (Phase MAP-1B): official zones of one data set in a map view, as GeoJSON. Local verification
only; a separate process from the Location API. For drawing, never the answer for a point.

* ``engine``    hazard-neutral: index reference + view + limits -> display features (no hazard name, no class)
* ``cover``     how much of the view lies in the data set's service prefectures (N03)
* ``datasets``  the registered data sets and, per source format, the original attribute names (hazard adapters)
* ``api``       request checks, states, GeoJSON;  ``server``: HTTP
"""
