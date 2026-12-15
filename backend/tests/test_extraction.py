"""Automatic plot extraction on synthetic images (no real village data)."""

from pathlib import Path

import numpy as np
import shapely

from app.spatial.extraction import ExtractionParams, assign_words, extract_plots, read_pnm
from tests import synthetic_files as sf


def _grid(tmp_path: Path) -> np.ndarray:
    path = tmp_path / "grid.ppm"
    path.write_bytes(sf.plot_grid_rgb())
    return read_pnm(path)


def test_grid_becomes_adjacent_plots_without_gaps_or_overlaps(tmp_path: Path) -> None:
    result = extract_plots(_grid(tmp_path))

    polygons = [p.polygon for p in result.plots]
    assert len(polygons) == 6  # the separate legend box is dropped
    assert all(p.is_valid for p in polygons)
    union = shapely.union_all(polygons)
    assert abs(union.area - sum(p.area for p in polygons)) < 1e-6  # no overlaps
    # The plots tile the 90x60 px block; the outer boundary line is included.
    assert 90 * 60 <= union.area <= 96 * 66
    assert len(shapely.get_parts(union)) == 1


def test_legend_kept_when_cluster_filter_disabled(tmp_path: Path) -> None:
    result = extract_plots(
        _grid(tmp_path), ExtractionParams(largest_cluster_only=False, min_area_px=10)
    )
    assert len(result.plots) == 7


def test_ocr_words_assigned_to_plot_under_centre() -> None:
    labels = np.zeros((10, 20), dtype=np.int32)
    labels[:, :10] = 1
    labels[:, 10:] = 2
    header = "\t".join(
        [
            "level",
            "page_num",
            "block_num",
            "par_num",
            "line_num",
            "word_num",
            "left",
            "top",
            "width",
            "height",
            "conf",
            "text",
        ]
    )
    rows = [
        "5\t1\t1\t1\t1\t1\t6\t6\t6\t6\t91.5\t12",
        "5\t1\t1\t1\t1\t2\t9\t3\t3\t3\t40.0\t13",
        "5\t1\t1\t1\t1\t3\t39\t9\t9\t9\t88.0\t45/2",
        "5\t1\t1\t1\t1\t4\t39\t9\t3\t3\t99.0\tabc",
        "4\t1\t1\t1\t1\t0\t0\t0\t60\t30\t-1\t",
    ]
    readings = assign_words("\n".join([header, *rows]), labels, upscale=3)

    assert readings[1].text == "12" and readings[1].confidence == 91.5
    assert readings[1].alternatives == ["13"]
    assert readings[2].text == "45/2"
