"""Matched finite-thickness stripline field control for the complex sheet patch."""

import argparse
import json
import math
from pathlib import Path
from unittest.mock import patch

import numpy as np

from tests import stripline_fixture as f
from tests.coax_resonator_fixture import loaded_openems_dll, runtime_identity, sha
from tests.sheet_impedance_fixture import write_json


MESHES = (8,12,16)
KINDS = ("pec","backed-strip","backed")
CLOCK_PS = {8:.060040,12:.0407165,16:.0425904}
CAP_S = 24e-9


def build(n,kind):
    if n not in MESHES or kind not in KINDS:
        raise ValueError("Choose the declared stripline resolution and loss control")
    metal = f.Simulation.metal

    def selected_metal(sim,name,*args,**kwargs):
        if name=="grounds" and kind=="backed-strip":
            kwargs["conductivity"] = None
        return metal(sim,name,*args,**kwargs)

    with patch.object(f.Simulation,"metal",selected_metal):
        sim = f.build(n,"pec" if kind=="pec" else "copper-sheet")
    x,y,z = [np.asarray(sim.mesh.GetLines(a)) for a in "xyz"]
    if kind!="pec":
        width,height = f.B*f.WIDTH_RATIO,f.COPPER_T/2
        sim.metal("strip_opaque_core").AddBox([x[0],-width/2,-height],[x[-1],width/2,height],priority=9)
    for prop in sim.csx.GetAllProperties():
        prop.SetColor((128,128,128),alpha=prop.GetFillColor()[3])
    if sim.csx.Update():
        raise ValueError("Invalid opaque-backed line geometry")
    dt = .75*CLOCK_PS[n]*1e-12
    steps = math.ceil(CAP_S/dt)
    sim.fdtd.SetTimeStep(dt)
    sim.fdtd.SetNumberOfTimeSteps(steps)
    sim.max_timesteps = steps
    grid = [len(x),len(y),len(z)]
    return sim,dict(mesh=n,kind=kind,grid=grid,cells=math.prod(grid),dt_s=dt,steps=steps,end_db=-70.,threads=4)


def spectra(raw,n):
    v = np.asarray(f.UI_data([f"v{p}_{j}_{h}" for p in range(6) for j in range(3) for h in range(2)],
                             str(raw),f.FREQUENCIES).ui_f_val).reshape(6,3,2,-1).sum(axis=2)
    i = np.asarray(f.UI_data([f"i{p}_{j}" for p in range(6) for j in range(2)],
                             str(raw),f.FREQUENCIES).ui_f_val).reshape(6,2,-1)
    local,z = f.extract(v,i,4/n*1e-3)
    return dict(f=f.FREQUENCIES,v=v,i=i,gamma=f.propagation(v),z=z,local_gamma=local)


def acquire(out,n,kind,expected_sha,prepare_only=False):
    out = Path(out).resolve()
    if out.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Keep the line records outside the repository")
    if sha(loaded_openems_dll())!=expected_sha.lower():
        raise ValueError("The selected native DLL differs from the declared build")
    sim,row = build(n,kind)
    out.mkdir(parents=True,exist_ok=False)
    sim.fdtd.Write2XML(str(out/"input.xml"))
    row.update(runtime=runtime_identity(),openems_sha256=expected_sha.lower(),input_sha256=sha(out/"input.xml"),
               source_sha256=sha(__file__),base_fixture_sha256=sha(f.__file__))
    operator,_ = build(n,kind)
    operator.fdtd.SetTimeStep(0.)
    operator.fdtd.Write2XML(str(out/"operator-input.xml"))
    row["operator_input_sha256"] = sha(out/"operator-input.xml")
    write_json(out/"plan.json",row)
    if prepare_only:
        return row
    setup = operator.run(str(out/"operator"),threads=4,setup_only=True,exact=True,echo=True)
    stable = setup.get("timestep_s",0.)
    if setup.get("grid")!=row["grid"] or setup.get("timesteps") is not None or not 0<row["dt_s"]<=.8*stable:
        raise ValueError("The native operator did not admit the common clock")
    sim.run(str(out/"raw"),threads=4,engine="cpu",exact=True,echo=True,dump_statistics=True)
    run = sim.run_stats
    stats = np.loadtxt(out/"raw/openEMS_stats.txt",comments="%",ndmin=1)
    if (stats.shape!=(6,) or not np.isfinite(stats).all() or np.any(stats<=0) or stats[0]!=row["cells"]
            or not math.isclose(stats[1],row["dt_s"],rel_tol=1e-10) or stats[2]!=run.get("timesteps")
            or not math.isclose(stats[3],stats[1]*stats[2],rel_tol=1e-10) or run.get("grid")!=row["grid"]
            or run.get("engine")!="cpu" or run.get("threads")!=4):
        raise ValueError("Native line receipt differs from the declared grid or clock")
    data = spectra(out/"raw",n)
    if not all(np.isfinite(value).all() for value in data.values()):
        raise ValueError("Nonfinite stripline probe spectrum")
    with (out/"data.npz").open("xb") as stream:
        np.savez_compressed(stream,**data)
    energy = run.get("final_energy_db")
    if energy is None:
        energy = run.get("final_energy_bound_db")
    pulse = run.get("excitation_timesteps")
    natural = bool(run.get("converged") is True and run.get("hit_timestep_limit") is False and pulse is not None
                   and pulse<=stats[2]<row["steps"] and energy is not None and energy<=row["end_db"])
    report = dict(plan_sha256=sha(out/"plan.json"),data_sha256=sha(out/"data.npz"),natural=natural,
                  steps=int(stats[2]),seconds=float(stats[4]),energy_db=energy,operator_dt_s=stable)
    write_json(out/"report.json",report)
    return report


def increments(root,n):
    gamma,receipts,identities = {},{},[]
    for kind in KINDS:
        path = Path(root)/f"n{n}-{kind}"
        plan = json.loads((path/"plan.json").read_bytes())
        report = json.loads((path/"report.json").read_bytes())
        if (plan["mesh"]!=n or plan["kind"]!=kind or plan["input_sha256"]!=sha(path/"input.xml")
                or report["plan_sha256"]!=sha(path/"plan.json") or report["data_sha256"]!=sha(path/"data.npz")
                or plan["source_sha256"]!=sha(__file__) or plan["base_fixture_sha256"]!=sha(f.__file__)):
            raise ValueError("The retained line input or spectra changed")
        identities.append((plan["grid"],plan["dt_s"],plan["steps"],plan["openems_sha256"]))
        data = spectra(path/"raw",n)
        with np.load(path/"data.npz",allow_pickle=False) as record:
            for key,value in data.items():
                np.testing.assert_array_equal(value,record[key])
        gamma[kind] = data["gamma"]
        receipts[kind] = report
    if any(identity!=identities[0] for identity in identities[1:]):
        raise ValueError("The loss increments require the same grid, clock and native build")
    values = dict(strip=gamma["backed-strip"]-gamma["pec"],
                  incremental_ground=gamma["backed"]-gamma["backed-strip"],total=gamma["backed"]-gamma["pec"])
    return dict(mesh=n,receipts=receipts,center_per_m={name:[[float(z.real),float(z.imag)] for z in data[:,20]]
                                                         for name,data in values.items()})


def main(*, supervise=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("prepare","acquire","increments"))
    parser.add_argument("--mesh",type=int,choices=MESHES,default=8)
    parser.add_argument("--kind",choices=KINDS,default="pec")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args()
    if args.action=="increments":
        result = increments(args.out,args.mesh)
    else:
        if not args.expected_sha256:
            parser.error("The isolated native build SHA-256 is required")
        if supervise and args.action == "acquire":
            from tests.fixture_deadline import launch
            return launch("tests.sheet_impedance_line_fixture")
        result = acquire(args.out,args.mesh,args.kind,args.expected_sha256,args.action=="prepare")
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main(supervise=True)
