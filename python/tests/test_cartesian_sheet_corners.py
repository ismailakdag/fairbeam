"""Geometry, admission and comparison controls for the sheet-corner field fixture."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import numpy as np

from tests import stripline_corner_fixture as fixture


class CornerGeometry(unittest.TestCase):
    def test_face_order_retains_geometry_and_common_clock(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for n, expected_cells in ((8, 329868), (16, 777504)):
                with self.subTest(mesh=n):
                    paths = {}
                    for variant in fixture.VARIANTS:
                        model, plan = fixture.build(n, variant)
                        path = root/f"{n}-{variant}.xml"
                        model.fdtd.Write2XML(str(path))
                        paths[variant] = path
                        strip, = model.csx.GetPropertiesByName("strip")
                        for face in strip.GetAllPrimitives():
                            bounds = np.asarray(face.GetBoundBox())
                            for axis, coords in zip("xyz", bounds.T):
                                lines = model.mesh.GetLines(axis)
                                for value in coords:
                                    self.assertIn(value, lines)
                        self.assertEqual(plan["cells"], expected_cells)
                        self.assertEqual(plan["dt_s"], fixture.STEP_S[n])
                    a, b = [paths[v] for v in fixture.VARIANTS[1:]]
                    self.assertNotEqual(fixture.canonical_input(a), fixture.canonical_input(b))
                    self.assertEqual(fixture.canonical_input(a, ignore_face_order=True),
                                     fixture.canonical_input(b, ignore_face_order=True))

                    def properties(path):
                        return {p.get("Name"): p for p in
                                ET.parse(path).find("ContinuousStructure/Properties")}

                    core = None
                    surface = None
                    for variant, path in paths.items():
                        props = properties(path)
                        self.assertEqual(props["strip"].tag,
                                         "Metal" if variant == "pec" else "ConductingSheet")
                        self.assertEqual(props["grounds"].tag, "Metal")
                        faces = props["strip"].find("Primitives")
                        self.assertEqual(len(faces), 4)
                        self.assertEqual({face.get("Priority") for face in faces}, {"10"})
                        corners = []
                        for face in faces:
                            corners.append(tuple(tuple(sorted(point.attrib.items())) for point in
                                                 (face.find("P1"), face.find("P2"))))
                        if surface is not None:
                            self.assertEqual(surface, sorted(corners))
                        surface = sorted(corners)
                        box, = props["strip_opaque_core"].find("Primitives")
                        box.attrib.pop("ID", None)
                        self.assertEqual(box.get("Priority"), "9")
                        actual = ET.canonicalize(ET.tostring(box, encoding="unicode"))
                        if core is not None:
                            self.assertEqual(core, actual)
                        core = actual

    def test_fallback_geometries_have_no_equal_priority_corner(self):
        with tempfile.TemporaryDirectory() as folder:
            for variant in fixture.CONTROLS:
                with self.subTest(variant=variant):
                    model, _ = fixture.build(8, variant)
                    path = Path(folder)/f"{variant}.xml"
                    model.fdtd.Write2XML(str(path))
                    props = {p.get("Name"): p for p in ET.parse(path).find("ContinuousStructure/Properties")}
                    faces = props["strip"].find("Primitives")
                    if variant == "single-sheet":
                        self.assertEqual(len(faces), 1)
                        self.assertNotIn("strip_opaque_core", props)
                    else:
                        self.assertEqual(len(faces), 4)
                        self.assertEqual(sorted(face.get("Priority") for face in faces), ["10", "10", "11", "11"])


class CornerComparison(unittest.TestCase):
    def test_unchanged_loss_and_natural_stop_are_both_required(self):
        base = {
            "mesh": 8, "grid": [1, 1, 1], "dt_s": fixture.STEP_S[8], "max_steps": 100,
            "cells": 1, "engine": "cpu", "profile": "enabled", "runtime": {"openEMS.dll": "example"},
        }
        steps = {"native_steps": 50, "physical_s": 1., "seconds": 1., "natural": True, "end_db": -70.}
        g = np.full((2, 41), 0.1+2j)
        for perturbation, natural, expected in ((0., True, True), (.01, True, False), (0., False, False)):
            records = {
                variant: (base | {"variant": variant},
                          steps | {"natural": (natural or variant != "vertical-first")},
                          {"gamma": g + loss})
                for variant, loss in zip(fixture.VARIANTS, (0., .09+.08j, .09+perturbation+.08j))
            }
            with self.subTest(perturbation=perturbation, natural=natural), \
                    patch.object(fixture, "read_case", side_effect=lambda path: records[path.name]), \
                    patch.object(fixture, "canonical_input", return_value="matched"), \
                    patch.object(fixture, "trace_comparison", return_value={"v": {"exact": perturbation == 0.}}):
                result = fixture.compare(Path("unused"), 8)
                self.assertEqual(result["order_regression_passes"], expected)
                np.testing.assert_allclose(result["horizontal_center_np_m"], [.09, .09])
                np.testing.assert_allclose(result["horizontal_center_rad_m"], [.08, .08])

    def test_parity_refuses_enabled_sheet_order_pair(self):
        base = dict(mesh=8, variant="horizontal-first", grid=[1, 1, 1], dt_s=fixture.STEP_S[8],
                    max_steps=100, engine="cpu")
        records = [(base | {"profile": profile}, {}, {}) for profile in ("disabled", "enabled")]
        with patch.object(fixture, "read_case", side_effect=records), \
                patch.object(fixture, "canonical_input", return_value="matched"):
            with self.assertRaisesRegex(ValueError, "control geometries"):
                fixture.parity(Path("unused1"), Path("unused2"))


if __name__ == "__main__":
    unittest.main()
