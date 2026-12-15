"""Public read access to *published* plots and map imagery.

Only plots of a village's current published version are ever exposed. Drafts,
superseded versions and inactive villages return 404.
"""

import json
import uuid
from typing import Any

from geoalchemy2.shape import to_shape
from pyproj import Transformer
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.models.geography import Village
from app.models.maps import MapVersion
from app.repositories.plot_repository import PlotRepository
from app.schemas.lookup import (
    MapImage,
    NeighbourPlot,
    PlotDetail,
    SearchMatch,
    SearchResponse,
    VillageMapResponse,
)
from app.services.lookup_service import LookupService, map_accuracy, version_ref
from app.services.village_service import to_summary
from app.spatial.geometry import normalize_khasra_number, to_geojson

# Neighbours: plots touching or within 1 m (digitized shared edges are rarely exact).
_NEIGHBOURS_SQL = """
SELECT n.id, n.khasra_number FROM khasra_plots p
JOIN khasra_plots n ON n.map_version_id = p.map_version_id AND n.id <> p.id
WHERE p.id = :id AND n.geometry && ST_Expand(p.geometry, 0.00002)
  AND ST_DWithin(n.geometry::geography, p.geometry::geography, 1.0)
ORDER BY n.khasra_number_normalized
LIMIT 50
"""

_FEATURES_SQL = """
SELECT id, khasra_number, area_sq_m, ST_AsGeoJSON(geometry, 8) AS geom,
       ST_AsGeoJSON(ST_PointOnSurface(geometry), 8) AS label
FROM khasra_plots
WHERE map_version_id = :v {bbox}
ORDER BY khasra_number_normalized, id
"""

_EXTENT_SQL = """
SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e)
FROM (SELECT ST_Extent(geometry) AS e FROM khasra_plots WHERE map_version_id = :v) s
"""

_SEARCH_SQL = """
SELECT id, khasra_number, khasra_number_normalized = :q AS exact FROM khasra_plots
WHERE map_version_id = :v AND khasra_number_normalized LIKE :prefix ESCAPE '\\'
ORDER BY exact DESC, length(khasra_number_normalized), khasra_number_normalized
LIMIT 20
"""

OSM_ATTRIBUTION = (
    "Cadastral map: published village map version. Basemap © OpenStreetMap contributors."
)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class PublicMapService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self._s = session
        self._settings = settings
        self._lookup = LookupService(session, settings)
        self._plots = PlotRepository(session)

    def published(self, village_code: str) -> tuple[Village, MapVersion]:
        return self._lookup.published_village(village_code)

    # ------------------------------------------------------------------ plots
    def plot_detail(self, plot_id: uuid.UUID) -> PlotDetail:
        plot = self._plots.get(plot_id)
        if plot is None:
            raise NotFoundError("Plot not found")
        village_code = self._s.execute(
            text(
                "SELECT village_code FROM villages WHERE id = :id AND is_active "
                "AND current_published_version_id = :v"
            ),
            {"id": plot.village_id, "v": plot.map_version_id},
        ).scalar_one_or_none()
        if village_code is None:  # draft, superseded, or inactive village
            raise NotFoundError("Plot not found")
        village, version = self.published(village_code)
        geom = to_shape(plot.geometry)
        label = geom.representative_point()
        neighbours = [
            NeighbourPlot(plot_id=r.id, khasra_number=r.khasra_number)
            for r in self._s.execute(text(_NEIGHBOURS_SQL), {"id": plot.id})
        ]
        return PlotDetail(
            plot_id=plot.id,
            khasra_number=plot.khasra_number,
            village=to_summary(village),
            area_sq_m=plot.area_sq_m,
            geometry=to_geojson(geom),
            label_point=[round(label.x, 8), round(label.y, 8)],
            neighbours=neighbours,
            map_version=version_ref(version),
            map_accuracy=map_accuracy(version),
        )

    def plots_geojson(
        self, village_code: str, bbox: tuple[float, float, float, float] | None
    ) -> dict[str, Any]:
        village, version = self.published(village_code)
        params: dict[str, Any] = {"v": version.id}
        where = ""
        if bbox is not None:
            where = "AND geometry && ST_MakeEnvelope(:w, :s, :e, :n, 4326)"
            params |= dict(zip(("w", "s", "e", "n"), bbox, strict=True))
        features = [
            {
                "type": "Feature",
                "id": str(r.id),
                "geometry": json.loads(r.geom),
                "properties": {
                    "plot_id": str(r.id),
                    "khasra_number": r.khasra_number,
                    "area_sq_m": r.area_sq_m,
                    "label_point": json.loads(r.label)["coordinates"],
                },
            }
            for r in self._s.execute(text(_FEATURES_SQL.format(bbox=where)), params)
        ]
        return {
            "type": "FeatureCollection",
            "village_id": village.village_code,
            "map_version_id": str(version.id),
            "version_number": version.version_number,
            "features": features,
        }

    def search(self, village_code: str, number: str) -> SearchResponse:
        _, version = self.published(village_code)
        q = normalize_khasra_number(number)
        rows = self._s.execute(
            text(_SEARCH_SQL), {"v": version.id, "q": q, "prefix": f"{_escape_like(q)}%"}
        )
        return SearchResponse(
            village_id=village_code,
            query=number,
            items=[
                SearchMatch(
                    plot_id=r.id,
                    khasra_number=r.khasra_number,
                    match="exact" if r.exact else "prefix",
                )
                for r in rows
            ],
        )

    # ------------------------------------------------------------------ map
    def village_map(self, village_code: str, api_prefix: str) -> VillageMapResponse:
        village, version = self.published(village_code)
        extent = self._s.execute(text(_EXTENT_SQL), {"v": version.id}).one()
        if extent[0] is None:
            raise NotFoundError("The published map has no plots")
        return VillageMapResponse(
            village_id=village.village_code,
            map_version=version_ref(version),
            bbox=[float(v) for v in extent],
            plots_url=f"{api_prefix}/villages/{village.village_code}/plots",
            image=self._image(village, version, api_prefix),
            source_crs=version.source_crs,
            map_accuracy=map_accuracy(version),
            attribution=OSM_ATTRIBUTION,
        )

    def _image(self, village: Village, version: MapVersion, api_prefix: str) -> MapImage | None:
        """Corners of the georeferenced raster in lon/lat.

        The preview PNG covers exactly the processed raster, so its corners are the
        raster corners mapped through the saved affine geotransform, then reprojected
        from the source CRS to EPSG:4326.
        """
        params = version.transformation_params or {}
        gt = params.get("geotransform")
        meta = version.source_metadata or {}
        if not (version.preview_key and gt and version.source_crs and meta.get("width")):
            return None
        w, h = float(meta["width"]), float(meta["height"])
        to_ll = Transformer.from_crs(version.source_crs, "EPSG:4326", always_xy=True)
        corners = []
        for px, py in ((0, 0), (w, 0), (w, h), (0, h)):
            x = gt[0] + gt[1] * px + gt[2] * py
            y = gt[3] + gt[4] * px + gt[5] * py
            lng, lat = to_ll.transform(x, y)
            corners.append([round(lng, 8), round(lat, 8)])
        return MapImage(
            url=f"{api_prefix}/villages/{village.village_code}/map/image?v={version.id}",
            coordinates=corners,
        )
