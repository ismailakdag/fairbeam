"""Serial CPU field regression for the compile-time sheet-corner experiment (#481)."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET

import numpy as np

from tests import stripline_fixture as f


MESHES = (8, 16)
VARIANTS = ("pec", "horizontal-first", "vertical-first")
CONTROLS = ("single-sheet", "different-priority")
STEP_S = {8: 45.03e-15, 16: 31.9428e-15}
CAP_S = 24e-9
END_DB = -70.
ORDER_LIMIT = 1e-6  # Np/m, same model and clock with either primitive order
PROFILES = ("stock", "disabled", "enabled")
METAL = f.Simulation.metal
VOLTAGES = [f"v{p}_{j}_{h}" for p in range(6) for j in range(3) for h in range(2)]
CURRENTS = [f"i{p}_{j}" for p in range(6) for j in range(2)]
RAW_NAMES = VOLTAGES + CURRENTS + ["et", "ht"] + [
    f"group_1_{member}_port_{kind}_1" for member in range(2) for kind in ("it", "ut")]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


class SideFirst:
    def __init__(self, prop):
        self.prop, self.boxes = prop, []

    def AddBox(self, start, stop, priority):
        self.boxes.append((list(start), list(stop), priority))
        if len(self.boxes) == 4:
            for a, b, p in sorted(self.boxes, key=lambda row: row[0][2] == row[1][2]):
                self.prop.AddBox(a, b, priority=p)


def build(n, variant):
    if n not in MESHES or variant not in VARIANTS + CONTROLS:
        raise ValueError("Select the declared resolution and face ordering")
    buffered = []

    def metal(sim, name, *args, **kwargs):
        if name == "grounds":
            kwargs["conductivity"] = None
        prop = METAL(sim, name, *args, **kwargs)
        if name == "strip" and variant == "vertical-first":
            obj = SideFirst(prop)
            buffered.append(obj)
            return obj
        return prop

    with patch.object(f.Simulation, "metal", metal):
        sim = f.build(n, "pec" if variant == "pec" else "copper-sheet",
                      geometry_thickness=0. if variant == "single-sheet" else f.COPPER_T)
    if variant == "vertical-first" and (len(buffered) != 1 or len(buffered[0].boxes) != 4):
        raise ValueError("Expected the same four finite-strip faces")
    axes = [np.asarray(sim.mesh.GetLines(axis)) for axis in "xyz"]
    if variant != "single-sheet":
        x = axes[0]
        width, height = f.B * f.WIDTH_RATIO, f.COPPER_T / 2
        sim.metal("strip_opaque_core").AddBox([x[0], -width/2, -height],
                                              [x[-1], width/2, height], priority=9)
    if variant == "different-priority":
        strip, = sim.csx.GetPropertiesByName("strip")
        for face in strip.GetAllPrimitives():
            bounds = np.asarray(face.GetBoundBox())
            if bounds[0, 1] == bounds[1, 1]:
                face.SetPriority(11)
    for prop in sim.csx.GetAllProperties():
        prop.SetColor((128, 128, 128), alpha=prop.GetFillColor()[3])
    if sim.csx.Update():
        raise ValueError("Invalid stripline corner-control geometry")
    clock = STEP_S[n]
    steps = math.ceil(CAP_S / clock)
    sim.fdtd.SetTimeStep(clock)
    sim.fdtd.SetNumberOfTimeSteps(steps)
    sim.max_timesteps = steps
    grid = [len(axis) for axis in axes]
    return sim, dict(mesh=n, variant=variant, grid=grid, cells=math.prod(grid), dt_s=clock,
                     max_steps=steps, end_db=END_DB, threads=4)


def canonical_input(path, *, ignore_face_order=False):
    root = ET.parse(path).getroot()
    for parent in root.iter():
        for node in list(parent):
            if node.tag in ("FillColor", "EdgeColor"):
                parent.remove(node)
    if ignore_face_order:
        strip, = [p for p in root.find("ContinuousStructure/Properties") if p.get("Name") == "strip"]
        faces = strip.find("Primitives")
        rows = []
        for face in list(faces):
            face.attrib.pop("ID", None)
            rows.append(ET.canonicalize(ET.tostring(face, encoding="unicode"), strip_text=True))
            faces.remove(face)
        for row in sorted(rows):
            faces.append(ET.fromstring(row))
    return ET.canonicalize(ET.tostring(root, encoding="unicode"), strip_text=True)


def runtime_fingerprint():
    prefix = os.environ.get("OPENEMS_INSTALL_PATH")
    if not prefix:
        raise ValueError("Supply the isolated openEMS prefix in OPENEMS_INSTALL_PATH")
    base = Path(prefix)
    names = ("openEMS.dll", "CSXCAD.dll", "libopenEMS.so", "libCSXCAD.so", "libopenEMS.dylib", "libCSXCAD.dylib")
    result = {}
    for folder in (base, base/"bin", base/"lib"):
        for name in names:
            path = folder/name
            if path.is_file():
                result[name] = sha(path)
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel.GetModuleHandleW.restype = ctypes.c_void_p
        kernel.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint]
        for name in ("openEMS.dll", "CSXCAD.dll"):
            handle = kernel.GetModuleHandleW(name)
            buffer = ctypes.create_unicode_buffer(32768)
            if not handle or not kernel.GetModuleFileNameW(handle, buffer, len(buffer)):
                raise ValueError(f"Missing loaded native library: {name}")
            actual = Path(buffer.value).resolve()
            if name not in result or actual.parent not in (base.resolve(), (base/"bin").resolve(),
                                                           (base/"lib").resolve()):
                raise ValueError(f"Loaded library is outside the selected prefix: {name}")
            if result[name] != sha(actual):
                raise ValueError(f"Fingerprint differs from the loaded library: {name}")
    if not result:
        raise ValueError("The selected prefix has no native library to fingerprint")
    return result


def prepare(out, n, variant, profile):
    out = Path(out).resolve()
    if out.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Keep native artifacts in an external study directory")
    if profile not in PROFILES:
        raise ValueError("Select the source build profile")
    sim, plan = build(n, variant)
    runtime = runtime_fingerprint()
    out.mkdir(parents=True, exist_ok=False)
    sim.fdtd.Write2XML(str(out/"input.xml"))
    plan.update(engine="cpu", profile=profile, input_sha256=sha(out/"input.xml"),
                fixture_sha256=sha(__file__), stripline_fixture_sha256=sha(f.__file__), runtime=runtime)
    write_json(out/"plan.json", plan)
    return sim, plan


def spectra(raw, n):
    voltage = np.asarray(f.UI_data(VOLTAGES, str(raw), f.FREQUENCIES).ui_f_val).reshape(6, 3, 2, -1).sum(axis=2)
    current = np.asarray(f.UI_data(CURRENTS, str(raw), f.FREQUENCIES).ui_f_val).reshape(6, 2, -1)
    local, z = f.extract(voltage, current, 4/n*1e-3)
    return dict(f=f.FREQUENCIES, v=voltage, i=current, gamma=f.propagation(voltage), z=z, local_gamma=local)


def acquire(out, n, variant, profile):
    out = Path(out).resolve()
    sim, plan = prepare(out, n, variant, profile)
    operator, _ = build(n, variant)
    operator.fdtd.SetTimeStep(0.)
    bound = operator.run(str(out/"operator"), threads=4, exact=True, echo=True, engine="cpu", setup_only=True)
    stable = bound.get("timestep_s", 0.)
    if (not np.isfinite(stable) or stable <= 0 or plan["dt_s"] > .8*stable or
            bound.get("grid") != plan["grid"] or bound.get("timesteps") is not None):
        raise ValueError("Native setup did not admit the declared common clock")
    sim.run(str(out/"raw"), threads=4, exact=True, echo=True, engine="cpu", dump_statistics=True)
    run = sim.run_stats
    stats = np.loadtxt(out/"raw/openEMS_stats.txt", comments="%", ndmin=1)
    if (stats.shape != (6,) or not np.isfinite(stats).all() or np.any(stats <= 0) or
            stats[0] != plan["cells"] or not math.isclose(stats[1], plan["dt_s"], rel_tol=1e-10) or
            not 0 < stats[2] == run.get("timesteps") <= plan["max_steps"] or
            not math.isclose(stats[3], stats[2]*stats[1], rel_tol=1e-10) or
            run.get("grid") != plan["grid"] or run.get("threads") != 4 or run.get("engine") != "cpu"):
        raise ValueError("Native acquisition differs from the frozen mesh and time step")
    energy = run.get("final_energy_db")
    if energy is None:
        energy = run.get("final_energy_bound_db")
    pulse = run.get("excitation_timesteps")
    natural = bool(run.get("converged") is True and run.get("hit_timestep_limit") is False and
                   energy is not None and np.isfinite(energy) and energy <= END_DB and
                   pulse is not None and pulse <= stats[2] < plan["max_steps"])
    with (out/"data.npz").open("xb") as stream:
        np.savez_compressed(stream, **spectra(out/"raw", n))
    report = dict(plan_sha256=sha(out/"plan.json"), data_sha256=sha(out/"data.npz"), run=run,
                  native_cells=int(stats[0]), native_clock_s=float(stats[1]), native_steps=int(stats[2]),
                  physical_s=float(stats[3]), seconds=float(stats[4]), natural=natural,
                  end_db=energy, operator_dt_s=stable)
    write_json(out/"report.json", report)
    return report


def read_case(path):
    path = Path(path)
    plan = json.loads((path/"plan.json").read_bytes())
    report = json.loads((path/"report.json").read_bytes())
    if (plan["input_sha256"] != sha(path/"input.xml") or report["data_sha256"] != sha(path/"data.npz") or
            report["plan_sha256"] != sha(path/"plan.json") or plan["fixture_sha256"] != sha(__file__) or
            plan["stripline_fixture_sha256"] != sha(f.__file__)):
        raise ValueError("Capture or fixture identity changed")
    observed = spectra(path/"raw", plan["mesh"])
    with np.load(path/"data.npz", allow_pickle=False) as record:
        for key, value in observed.items():
            np.testing.assert_array_equal(value, record[key])
    return plan, report, observed


def trace_comparison(a, b):
    result = {}
    for name in RAW_NAMES:
        x, y = (np.loadtxt(path/"raw"/name, comments="%", ndmin=2) for path in (a, b))
        equal = np.array_equal(x, y)
        maximum = None
        if x.shape == y.shape and np.array_equal(x[:, 0], y[:, 0]):
            maximum = float(np.max(abs(x[:, 1:]-y[:, 1:]))/max(np.max(abs(x[:, 1:])), np.finfo(float).tiny))
        result[name] = dict(first_rows=len(x), second_rows=len(y), exact=bool(equal), relative_difference=maximum)
    return result


def compare(root, n):
    paths = {variant: Path(root)/f"n{n}"/variant for variant in VARIANTS}
    records = {key: read_case(path) for key, path in paths.items()}
    for variant, (plan, _, _) in records.items():
        if plan["mesh"] != n or plan["variant"] != variant:
            raise ValueError("Unexpected case in the order comparison")
    ref, horizontal, vertical = (records[v] for v in VARIANTS)
    same = ("grid", "dt_s", "max_steps", "engine", "profile", "runtime")
    if any(row[0][key] != ref[0][key] for row in (horizontal, vertical) for key in same):
        raise ValueError("Order comparison requires one native engine, clock and runtime option")
    if canonical_input(paths["horizontal-first"]/"input.xml", ignore_face_order=True) != canonical_input(
            paths["vertical-first"]/"input.xml", ignore_face_order=True):
        raise ValueError("The face-order pair differs in its physical model")
    delta_h, delta_v = (item[2]["gamma"]-ref[2]["gamma"] for item in (horizontal, vertical))
    first, second = delta_h.real, delta_v.real
    difference = float(np.max(abs(first-second)))
    natural = all(row[1]["natural"] for row in records.values())
    traces = trace_comparison(paths["horizontal-first"], paths["vertical-first"])
    return dict(mesh=n, cells=ref[0]["cells"], dt_s=ref[0]["dt_s"], profile=ref[0]["profile"], runtime=ref[0]["runtime"],
                horizontal_center_np_m=first[:, 20].tolist(), vertical_center_np_m=second[:, 20].tolist(),
                horizontal_center_rad_m=delta_h.imag[:, 20].tolist(),
                vertical_center_rad_m=delta_v.imag[:, 20].tolist(),
                max_order_delta_rad_m=float(np.max(abs(delta_h.imag-delta_v.imag))),
                max_order_delta_np_m=difference, all_sources_natural=natural, order_limit_np_m=ORDER_LIMIT,
                order_regression_passes=natural and difference <= ORDER_LIMIT,
                all_order_probe_arrays_exact=all(row["exact"] for row in traces.values()),
                sources={v: {k: records[v][1][k] for k in ("native_steps", "physical_s", "seconds", "natural", "end_db")}
                         for v in VARIANTS})


def parity(first, second):
    a, b = Path(first), Path(second)
    pa, ra, da = read_case(a)
    pb, rb, db = read_case(b)
    if (any(pa[k] != pb[k] for k in ("mesh", "variant", "grid", "dt_s", "max_steps", "engine")) or
            canonical_input(a/"input.xml") != canonical_input(b/"input.xml")):
        raise ValueError("Omitted-option parity requires matched inputs and run settings")
    profiles = (pa["profile"], pb["profile"])
    if profiles == ("disabled", "enabled"):
        if pa["variant"] not in CONTROLS + ("pec",):
            raise ValueError("Enabled parity is defined for the unaffected control geometries")
    elif profiles != ("stock", "disabled"):
        raise ValueError("Compare the stock and disabled builds or a disabled and enabled control")
    traces = trace_comparison(a, b)
    spectra_equal = all(np.array_equal(da[key], db[key]) for key in da)
    exact = all(row["exact"] for row in traces.values()) and spectra_equal and ra["native_steps"] == rb["native_steps"]
    return dict(exact=exact, natural=ra["natural"] and rb["natural"], spectra_exact=spectra_equal, traces=traces)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "run", "compare", "parity"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mesh", type=int, choices=MESHES, default=8)
    parser.add_argument("--variant", choices=VARIANTS + CONTROLS, default="pec")
    parser.add_argument("--profile", choices=PROFILES, help="source configuration for prepare or run")
    parser.add_argument("--other", type=Path)
    parser.add_argument("--require-order-independent", action="store_true")
    args = parser.parse_args()
    if args.action in ("prepare", "run") and args.profile is None:
        parser.error("prepare and run require --profile")
    if args.action == "prepare":
        _, result = prepare(args.out, args.mesh, args.variant, args.profile)
    elif args.action == "run":
        result = acquire(args.out, args.mesh, args.variant, args.profile)
    elif args.action == "compare":
        result = compare(args.out, args.mesh)
    else:
        if args.other is None:
            parser.error("parity requires --other")
        result = parity(args.out, args.other)
    print(json.dumps(result, indent=2, allow_nan=False))
    if args.action == "parity" and not (result["exact"] and result["natural"]):
        raise SystemExit(1)
    if args.action == "compare" and args.require_order_independent and not result["order_regression_passes"]:
        raise SystemExit(1)


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "run":
        from tests.fixture_deadline import launch
        launch("tests.stripline_corner_fixture")
    else:
        main()
