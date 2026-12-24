"""Opt-in fixed-absorber and duration controls for the double-stub fixture."""

import argparse
from contextlib import contextmanager
import json
import math
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET

import numpy as np


LAYERS = 16
CLOCK_SCALE = 1.5
TAPER_MM = (3., 2.8, 2.6, 2.4, 2.2, 2., 1.5, 1.5)


def split_absorber(axis, lower, upper):
    """Split the original eight cells on each open face, at fixed extent."""
    axis = np.asarray(axis)
    indices = list(range(8)) if lower else []
    if upper:
        indices.extend(range(len(axis)-9, len(axis)-1))
    if len(set(indices)) != len(indices):
        raise ValueError("The absorber faces overlap")
    points = [(axis[i]+axis[i+1])/2 for i in indices]
    result = np.sort(np.r_[axis, points])
    if len(result) != len(axis)+len(indices) or np.any(np.diff(result) <= 0):
        raise ValueError("The absorber subdivision is ambiguous")
    return result


def taper_axis(axis):
    """Replace six uniform exterior cells per axial face by a fixed taper."""
    axis = np.asarray(axis)
    if (not np.allclose(np.diff(axis[16:23]), 3., rtol=1e-10, atol=1e-12)
            or not np.allclose(np.diff(axis[-23:-16]), 3., rtol=1e-10, atol=1e-12)):
        raise ValueError("The axial taper requires six 3 mm cells before each PML")
    lower = axis[16]+np.r_[0., np.cumsum(TAPER_MM[::-1])]
    upper = axis[-23]+np.r_[0., np.cumsum(TAPER_MM)]
    lower[-1], upper[-1] = axis[22], axis[-17]
    result = np.r_[axis[:16], lower, axis[23:-23], upper, axis[-16:]]
    if (len(result) != len(axis)+4 or np.any(np.diff(result) <= 0)
            or not np.array_equal(result[:17], axis[:17])
            or not np.array_equal(result[-17:], axis[-17:])
            or not np.isclose(np.min(np.diff(result)), np.min(np.diff(axis)), rtol=1e-12)):
        raise ValueError("The prescribed axial geometry changed")
    return result


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("Use a positive finite value")
    return number


@contextmanager
def configuration(cap_ns, axial_taper=False):
    from tests import double_stub_local_fixture as f

    if not math.isfinite(cap_ns) or cap_ns <= 0:
        raise ValueError("The numerical time cap must be positive and finite")
    original_mesh, original_clock = f.mesh, f.clock
    original_identity, original_simulation = f.identity, f.f.Simulation

    def mesh(layout, n, expanded=False):
        axes = original_mesh(layout, n, expanded)
        if layout != "thin-edge":
            return axes
        x, y, z = (split_absorber(axis, lower, upper) for axis, (lower, upper) in
                   zip(axes, ((True, True), (True, True), (False, True)), strict=True))
        return (taper_axis(x) if axial_taper else x), y, z

    def clock(layout, n):
        dt, steps = original_clock(layout, n)
        if layout != "thin-edge":
            return dt, steps
        dt *= CLOCK_SCALE
        return dt, math.ceil(cap_ns*1e-9/dt)

    def simulation(*args, **kwargs):
        if kwargs.get("boundaries") != ["PML_8"]*4+["PEC", "PML_8"]:
            raise ValueError("Expected the original five open faces")
        kwargs["boundaries"] = ["PML_16"]*4+["PEC", "PML_16"]
        return original_simulation(*args, **kwargs)

    def identity(*args, **kwargs):
        return original_identity(*args, **kwargs) | {
            "absorber_control": dict(layers=LAYERS, clock_scale=CLOCK_SCALE,
                                     cap_ns=cap_ns, axial_taper=axial_taper)
        }

    with patch.multiple(f, mesh=mesh, clock=clock, identity=identity), \
            patch.object(f.f, "Simulation", simulation):
        yield f


def physical_signature(path, *, omit_cap=True, omit_grid=False):
    root = ET.parse(path).getroot()
    if omit_cap:
        root.find("FDTD").attrib.pop("NumberOfTimesteps")
    if omit_grid:
        structure = root.find("ContinuousStructure")
        structure.remove(structure.find("RectilinearGrid"))
    for parent in root.iter():
        for item in list(parent):
            if item.tag in ("FillColor", "EdgeColor"):
                parent.remove(item)
    return ET.canonicalize(ET.tostring(root, encoding="unicode"), strip_text=True)


def axes_from(path):
    grid = ET.parse(path).getroot().find("ContinuousStructure/RectilinearGrid")
    return tuple(np.fromstring(grid.findtext(axis+"Lines"), sep=",") for axis in "XYZ")


def directional(data, fixture, n, port):
    f = fixture.f
    beta = 2j*np.pi*f.FREQUENCIES/f.C0
    dx = fixture.geometry("thin-edge")[0]/n*1e-3
    voltage = data["v"][:, :, 1]
    current = data["i"].mean(axis=2)/np.cosh(beta*dx/2)
    planes = np.asarray(f.PLANES)*1e-3
    if port == 2:
        # Probe currents always point along +x. Express both plane pairs
        # in launch-to-receiver order with the axis pointing along -x.
        voltage = voltage[::-1, ::-1]
        current = -current[::-1, ::-1]
        planes = -planes[::-1, ::-1]
    elif port != 1:
        raise ValueError("Expected source port 1 or 2")
    forward = (voltage+f.Z0*current)/(2*np.sqrt(f.Z0))
    backward = (voltage-f.Z0*current)/(2*np.sqrt(f.Z0))
    scale = np.max(abs(forward), axis=(0, 1))
    if np.any(scale <= 0) or np.min(abs(forward)/scale) < .001:
        raise ValueError("Weak directional denominator")
    through = forward[1]/forward[0]*np.exp(beta*(planes[1]-planes[0])[:, None])
    return backward/forward, through


def read_control(root, params, cap_ns, axial_taper):
    with configuration(cap_ns, axial_taper) as f:
        path = f.case_path(root, *params)
        row, data = f.read_source(path, *params)
        gamma, through = directional(data, f, params[1], params[3])
    return path, row, gamma, through


def duration_comparison(earlier, later, params, earlier_cap_ns, cap_ns, axial_taper):
    if earlier_cap_ns >= cap_ns:
        raise ValueError("The earlier cap must be shorter than the later cap")
    path_a, row_a, gamma_a, through_a = read_control(earlier, params, earlier_cap_ns, axial_taper)
    path_b, row_b, gamma_b, through_b = read_control(later, params, cap_ns, axial_taper)
    if any(row_a[key] != row_b[key] for key in ("engine", "cells", "dt_s")):
        raise ValueError("The duration comparison requires one engine, grid and clock")
    if physical_signature(path_a/"input.xml") != physical_signature(path_b/"input.xml"):
        raise ValueError("The matched physical inputs differ beyond the numerical time cap")
    prefixes = {}
    for prefix, count in (("v", 3), ("i", 2), ("j", 2)):
        for port in range(2):
            for plane in range(2):
                for component in range(count):
                    name = f"{prefix}{port}_{plane}_{component}"
                    old = np.loadtxt(path_a/"raw"/name, comments="%", ndmin=2)
                    new = np.loadtxt(path_b/"raw"/name, comments="%", ndmin=2)
                    prefixes[name] = dict(samples=len(old), equal=bool(np.array_equal(old, new[:len(old)])))
    return dict(earlier=row_a, later=row_b, prefixes=prefixes,
                exact_prefix_count=sum(row["equal"] for row in prefixes.values()),
                max_reflection_delta=float(np.max(abs(gamma_b-gamma_a))),
                max_forward_through_delta=float(np.max(abs(through_b-through_a))),
                qualified=False)


def transition_comparison(earlier, later, params, cap_ns):
    path_a, row_a, gamma_a, through_a = read_control(earlier, params, cap_ns, False)
    path_b, row_b, gamma_b, through_b = read_control(later, params, cap_ns, True)
    if any(row_a[key] != row_b[key] for key in ("engine", "dt_s")):
        raise ValueError("The axial comparison requires one engine and clock")
    input_a, input_b = path_a/"input.xml", path_b/"input.xml"
    if physical_signature(input_a, omit_cap=False, omit_grid=True) != physical_signature(
            input_b, omit_cap=False, omit_grid=True):
        raise ValueError("The physical inputs differ beyond the grid")
    a, b = axes_from(input_a), axes_from(input_b)
    np.testing.assert_allclose(b[0], taper_axis(a[0]), rtol=2e-13, atol=2e-13)
    np.testing.assert_array_equal(b[1], a[1])
    np.testing.assert_array_equal(b[2], a[2])
    return dict(earlier=row_a, later=row_b,
                max_reflection_delta=float(np.max(abs(gamma_b-gamma_a))),
                max_forward_through_delta=float(np.max(abs(through_b-through_a))),
                qualified=False)


def main(*, supervise=False):
    from tests.fixture_deadline import CASE_SECONDS, launch

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "run", "evaluate", "compare",
                                           "compare-duration", "compare-transition"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mesh", type=int, choices=(4, 6, 8), default=8)
    parser.add_argument("--kind", choices=("through", "stub"), default="through")
    parser.add_argument("--port", type=int, choices=(1, 2), default=1)
    parser.add_argument("--expanded", action="store_true")
    parser.add_argument("--engine", choices=("cpu", "gpu"), default="gpu")
    parser.add_argument("--cap-ns", type=positive, default=60.)
    parser.add_argument("--wall-seconds", type=positive, default=CASE_SECONDS,
                        help=f"Shorten the per-run deadline (maximum {CASE_SECONDS} seconds)")
    parser.add_argument("--axial-taper", action="store_true")
    parser.add_argument("--earlier", type=Path)
    parser.add_argument("--earlier-cap-ns", type=positive, default=60.)
    args = parser.parse_args()
    if args.wall_seconds > CASE_SECONDS:
        parser.error(f"--wall-seconds cannot exceed {CASE_SECONDS}")
    root = args.out.resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("Keep the native field records outside the repository")
    if supervise and args.action == "run":
        return launch("tests.double_stub_absorber_fixture", case_seconds=args.wall_seconds)
    params = ("thin-edge", args.mesh, args.kind, args.port, args.expanded)
    if args.action == "compare-duration":
        if args.earlier is None:
            parser.error("compare-duration requires --earlier")
        result = duration_comparison(args.earlier.resolve(), root, params,
                                     args.earlier_cap_ns, args.cap_ns, args.axial_taper)
    elif args.action == "compare-transition":
        if args.earlier is None or not args.axial_taper:
            parser.error("compare-transition requires --earlier and --axial-taper")
        result = transition_comparison(args.earlier.resolve(), root, params, args.cap_ns)
    else:
        with configuration(args.cap_ns, args.axial_taper) as f:
            path = f.case_path(root, *params)
            if args.action == "prepare":
                f.prepare(path, *params)
                result = f.identity(*params)
            elif args.action == "run":
                result = f.run(path, *params, engine=args.engine)
            elif args.action == "evaluate":
                result = f.evaluate(root, "thin-edge", args.mesh, args.expanded)[0]
            else:
                result = f.compare(root, "thin-edge")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main(supervise=True)
