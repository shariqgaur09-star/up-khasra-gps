"""SYNTHETIC TEST DATA — NOT REAL CADASTRAL DATA.

Geometries here are deliberately placed around 0°N 0°E in the Gulf of Guinea
(open ocean) so they can never be confused with any real village, including
Gopali or Sakarpur Mafi. All identifiers are prefixed ``SYNTHETIC``.
"""

SYNTHETIC_VILLAGE_CODE = "SYNTHETIC-TEST-VILLAGE-A"

# A 0.01° x 0.01° square (~1.1 km) with corners (0,0) and (0.01,0.01), lon/lat, EPSG:4326.
SYNTHETIC_VILLAGE_BOUNDARY_WKT = "SRID=4326;MULTIPOLYGON(((0 0, 0.01 0, 0.01 0.01, 0 0.01, 0 0)))"

SYNTHETIC_POINT_INSIDE = (0.005, 0.005)  # (lng, lat)
SYNTHETIC_POINT_ON_EDGE = (0.01, 0.005)
SYNTHETIC_POINT_OUTSIDE = (0.02, 0.02)
