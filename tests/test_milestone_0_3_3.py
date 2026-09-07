"""Targeted regressions for exact pixel-to-UV conversion in milestone 0.3.3."""

import ast
from fractions import Fraction
from math import nextafter
from pathlib import Path
import tomllib
import unittest

from adaptive_atlas.core.uv_generation import (
    map_uv_coordinates_to_region,
    pixel_region_to_uv_rect,
)


REPOSITORY = Path(__file__).resolve().parents[1]
ATLAS_SIZE = 2048
REQUIRED_REGIONS = (
    (512, 0, 0),
    (256, 512, 256),
    (128, 768, 512),
    (64, 896, 640),
    (32, 960, 704),
)


class ExactPixelToUVTests(unittest.TestCase):
    def test_required_sizes_use_complete_exact_pixel_rectangles(self):
        for size, x, y in REQUIRED_REGIONS:
            with self.subTest(size=size):
                rectangle = pixel_region_to_uv_rect(
                    atlas_size=ATLAS_SIZE,
                    region_x=x,
                    region_y=y,
                    region_size=size,
                )
                self.assertEqual(float(Fraction(x, ATLAS_SIZE)), rectangle.min_u)
                self.assertEqual(float(Fraction(y, ATLAS_SIZE)), rectangle.min_v)
                self.assertEqual(
                    float(Fraction(x + size, ATLAS_SIZE)),
                    rectangle.max_u,
                )
                self.assertEqual(
                    float(Fraction(y + size, ATLAS_SIZE)),
                    rectangle.max_v,
                )
                self.assertEqual(float(Fraction(size, ATLAS_SIZE)), rectangle.width)
                self.assertEqual(float(Fraction(size, ATLAS_SIZE)), rectangle.height)

    def test_source_tile_corners_land_on_exact_allocation_corners(self):
        source_corners = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
        for size, x, y in REQUIRED_REGIONS:
            with self.subTest(size=size):
                rectangle = pixel_region_to_uv_rect(
                    atlas_size=ATLAS_SIZE,
                    region_x=x,
                    region_y=y,
                    region_size=size,
                )
                self.assertEqual(
                    (
                        (rectangle.min_u, rectangle.min_v),
                        (rectangle.max_u, rectangle.min_v),
                        (rectangle.max_u, rectangle.max_v),
                        (rectangle.min_u, rectangle.max_v),
                    ),
                    map_uv_coordinates_to_region(
                        source_corners,
                        atlas_size=ATLAS_SIZE,
                        region_x=x,
                        region_y=y,
                        region_size=size,
                    ),
                )

    def test_mixed_resolution_neighbors_share_one_identical_boundary(self):
        horizontal = tuple(
            pixel_region_to_uv_rect(
                atlas_size=ATLAS_SIZE,
                region_x=x,
                region_y=0,
                region_size=size,
            )
            for size, x in ((512, 0), (256, 512), (128, 768), (64, 896), (32, 960))
        )
        vertical = tuple(
            pixel_region_to_uv_rect(
                atlas_size=ATLAS_SIZE,
                region_x=1024,
                region_y=y,
                region_size=size,
            )
            for size, y in ((512, 0), (256, 512), (128, 768), (64, 896), (32, 960))
        )
        for left, right in zip(horizontal, horizontal[1:]):
            self.assertEqual(left.max_u, right.min_u)
        for lower, upper in zip(vertical, vertical[1:]):
            self.assertEqual(lower.max_v, upper.min_v)

    def test_interior_coordinates_never_cross_region_boundaries(self):
        source_values = (
            0.0,
            nextafter(0.0, 1.0),
            0.1,
            0.5,
            0.9,
            nextafter(1.0, 0.0),
            1.0,
        )
        source = tuple((value, 1.0 - value) for value in source_values)
        for size, x, y in REQUIRED_REGIONS:
            with self.subTest(size=size):
                rectangle = pixel_region_to_uv_rect(
                    atlas_size=ATLAS_SIZE,
                    region_x=x,
                    region_y=y,
                    region_size=size,
                )
                mapped = map_uv_coordinates_to_region(
                    source,
                    atlas_size=ATLAS_SIZE,
                    region_x=x,
                    region_y=y,
                    region_size=size,
                )
                self.assertTrue(
                    all(
                        rectangle.min_u <= u <= rectangle.max_u
                        and rectangle.min_v <= v <= rectangle.max_v
                        for u, v in mapped
                    )
                )


class PaddingRetirementTests(unittest.TestCase):
    def test_padding_is_not_referenced_by_active_geometry_or_uv_code(self):
        references = set()
        for path in REPOSITORY.rglob("*.py"):
            relative = path.relative_to(REPOSITORY).as_posix()
            if relative.startswith(("tests/", "scripts/")):
                continue
            if "padding_pixels" in path.read_text(encoding="utf-8"):
                references.add(relative)
        self.assertEqual({"editor/history.py", "properties.py"}, references)

    def test_n_panel_does_not_draw_the_legacy_padding_property(self):
        ui_source = (REPOSITORY / "ui" / "__init__.py").read_text(encoding="utf-8")
        self.assertNotIn("padding_pixels", ui_source)

    def test_version_changes_without_persistent_schema_change(self):
        manifest = tomllib.loads(
            (REPOSITORY / "blender_manifest.toml").read_text(encoding="utf-8")
        )
        self.assertEqual("0.3.4", manifest["version"])

        properties_tree = ast.parse(
            (REPOSITORY / "properties.py").read_text(encoding="utf-8")
        )
        schema_value = next(
            node.value.value
            for node in properties_tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "PROJECT_DATA_SCHEMA_VERSION"
                for target in node.targets
            )
            and isinstance(node.value, ast.Constant)
        )
        self.assertEqual(4, schema_value)


if __name__ == "__main__":
    unittest.main()
