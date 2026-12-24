"""Controls for the opt-in absorber fixture, without field propagation."""

import argparse
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import numpy as np

from tests import double_stub_absorber_fixture as absorber


class AbsorberFixtureTest(unittest.TestCase):
    def test_subdivision_and_taper_preserve_absorber_geometry(self):
        axis = np.arange(41)*3.
        split = absorber.split_absorber(axis, True, True)
        self.assertEqual(len(split), len(axis)+16)
        np.testing.assert_array_equal(np.intersect1d(axis, split), axis)
        np.testing.assert_array_equal(np.diff(split[:17]), np.full(16, 1.5))
        np.testing.assert_array_equal(np.diff(split[-17:]), np.full(16, 1.5))
        tapered = absorber.taper_axis(split)
        self.assertEqual(len(tapered), len(split)+4)
        np.testing.assert_array_equal(tapered[:17], split[:17])
        np.testing.assert_array_equal(tapered[-17:], split[-17:])
        np.testing.assert_array_equal(tapered[25:-25], split[23:-23])
        np.testing.assert_allclose(np.diff(tapered[-25:-16]), absorber.TAPER_MM)
        mismatched = split.copy()
        mismatched[17] += .1
        with self.assertRaises(ValueError):
            absorber.taper_axis(mismatched)

    def test_positive_finite_time_limits(self):
        self.assertEqual(absorber.positive("360"), 360.)
        for value in ("0", "-1", "nan", "inf"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                absorber.positive(value)

    def test_discrete_axial_taper_reference(self):
        from tests import double_stub_pml_reference as reference

        values = reference.reference()
        self.assertLess(values["lossless_pec_error"], 1e-9)
        np.testing.assert_allclose(
            [values["original"]["source"], values["axial_taper"]["source"],
             values["original"]["high"], values["axial_taper"]["high"]],
            [-52.910110, -54.797694, -6.896539, -15.648463], atol=2e-4, rtol=0)

    def test_frozen_mesh_and_clock_controls(self):
        from tests import double_stub_local_fixture as default_fixture

        args = ("thin-edge", 8, "through", 1, False)
        default = default_fixture.identity(*args)
        with absorber.configuration(60.) as f:
            short = f.identity(*args)
        with absorber.configuration(360.) as f:
            long = f.identity(*args)
        with absorber.configuration(60., axial_taper=True) as f:
            tapered = f.identity(*args)
        self.assertEqual(short["grid"], [471, 182, 49])
        self.assertEqual(short["cells"], 4_200_378)
        self.assertAlmostEqual(short["dt_s"], 4.51367156612454e-14, places=25)
        self.assertEqual(short["max_steps"], 1_329_295)
        self.assertEqual(long["max_steps"], 7_975_769)
        self.assertEqual(long["grid"], short["grid"])
        self.assertEqual(long["dt_s"], short["dt_s"])
        self.assertEqual(tapered["grid"], [475, 182, 49])
        self.assertEqual(tapered["cells"], 4_236_050)
        self.assertEqual(tapered["dt_s"], short["dt_s"])
        self.assertEqual(tapered["max_steps"], short["max_steps"])
        self.assertTrue(tapered["absorber_control"]["axial_taper"])
        self.assertEqual(default_fixture.identity(*args), default)

    def test_duration_prepare_has_same_physical_input(self):
        args = ("thin-edge", 8, "through", 1, False)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for length in (60., 360.):
                with absorber.configuration(length) as f:
                    f.prepare(root/str(int(length)), *args)
            first = root/"60"/"input.xml"
            second = root/"360"/"input.xml"
            self.assertEqual(absorber.physical_signature(first), absorber.physical_signature(second))
            xml = ET.parse(second).getroot()
            self.assertEqual(xml.find("FDTD/BoundaryCond").get("xmax"), "PML_16")
            self.assertEqual(int(xml.find("FDTD").get("NumberOfTimesteps")), 7_975_769)
            with absorber.configuration(60., axial_taper=True) as f:
                f.prepare(root/"taper", *args)
            tapered = root/"taper"/"input.xml"
            self.assertEqual(absorber.physical_signature(first, omit_cap=False, omit_grid=True),
                             absorber.physical_signature(tapered, omit_cap=False, omit_grid=True))
            original_axes, tapered_axes = absorber.axes_from(first), absorber.axes_from(tapered)
            np.testing.assert_allclose(tapered_axes[0], absorber.taper_axis(original_axes[0]),
                                       rtol=2e-13, atol=2e-13)
            np.testing.assert_array_equal(original_axes[1], tapered_axes[1])
            np.testing.assert_array_equal(original_axes[2], tapered_axes[2])

    def test_source_direction_for_both_ports(self):
        from tests import double_stub_local_fixture as fixture

        f = fixture.f
        beta = 2j*np.pi*f.FREQUENCIES/f.C0
        spacing = fixture.geometry("thin-edge")[0]/8*1e-3
        x = np.asarray(f.PLANES)[:, :, None]*1e-3
        for port, sign in ((1, 1), (2, -1)):
            # A matched traveling wave has no reflected voltage and unit
            # transmission after removal of the phase between the planes.
            v = np.exp(-sign*beta*x)
            i = sign*v/f.Z0
            data = dict(v=np.repeat(v[:, :, None, :], 3, axis=2),
                        i=i[:, :, None, :]*np.exp(-sign*beta*np.array([[-.5], [.5]])*spacing))
            with self.subTest(port=port):
                reflection, through = absorber.directional(data, fixture, 8, port)
                np.testing.assert_allclose(reflection, 0, atol=1e-12)
                np.testing.assert_allclose(through, 1, atol=1e-12, rtol=0)

    def test_reflected_wave_at_second_port(self):
        from tests import double_stub_local_fixture as fixture

        f = fixture.f
        beta = 2j*np.pi*f.FREQUENCIES/f.C0
        spacing = fixture.geometry("thin-edge")[0]/8*1e-3
        incident = np.array([[.4, .6], [.8, 1.]])[:, :, None]*np.ones_like(beta)
        reflected = incident*np.array([[.05j, .1], [.15, .2j]])[:, :, None]
        data = dict(v=np.repeat((incident+reflected)[:, :, None, :], 3, axis=2),
                    i=np.repeat(((reflected-incident)*np.cosh(beta*spacing/2)/f.Z0)[:, :, None, :], 2, axis=2))
        gamma, through = absorber.directional(data, fixture, 8, 2)
        np.testing.assert_allclose(gamma, (reflected/incident)[::-1, ::-1], atol=1e-12)
        np.testing.assert_allclose(abs(through[:, 0]), [.6, .5], atol=1e-12)

    def test_cli_can_only_shorten_wall_deadline(self):
        from tests import fixture_deadline

        with tempfile.TemporaryDirectory() as directory:
            args = ["fixture", "run", "--out", directory, "--cap-ns", "360"]
            for options, expected in (([], 1800), (["--wall-seconds", "60"], 60)):
                with patch.object(sys, "argv", args+options), patch.object(fixture_deadline, "launch") as launch:
                    absorber.main(supervise=True)
                    launch.assert_called_once_with("tests.double_stub_absorber_fixture", case_seconds=expected)
            with patch.object(sys, "argv", args+["--wall-seconds", "21600"]), \
                    patch.object(fixture_deadline, "launch") as launch, patch.object(sys, "stderr"), \
                    self.assertRaises(SystemExit) as error:
                absorber.main(supervise=True)
            self.assertEqual(error.exception.code, 2)
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
