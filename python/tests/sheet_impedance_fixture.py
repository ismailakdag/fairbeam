"""Opt-in interior-edge impedance comparison for the experimental CPU sheet law."""

import argparse
from itertools import islice
import json
import math
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import numpy as np

from tests.coax_resonator_fixture import loaded_openems_dll, runtime_identity, sha


MU0 = 4e-7*math.pi
EPS0 = 8.85418781762e-12
FMIN, FMAX = 1e9, 19e9
FREQUENCIES = np.linspace(2e9, 18e9, 65)
DZ_MM = .4
CAP_S = 12e-9
LIMITS = dict(physical=.01, discrete=.005, time=.005, waveform=2e-5)
# Conductivity, sheet thickness (mm), fixed clock (s), x/y edge spacing (mm).
CASES = {
    "strip-wide": (14.5e6,.020,31.9428e-15,.4,.2),
    "strip-narrow": (14.5e6,.020,31.9428e-15,.2,.4),
    "ground-wide": (14.5e6,.035,8.841117304698564e-15,.4,.2),
    "ground-narrow": (14.5e6,.035,8.841117304698564e-15,.2,.4),
    "nine-branch": (58e6,.0254,8.269079704173534e-14/4,.4,.2),
    "above-range": (58e6,.028,8.269079704173534e-14/4,.4,.2),
}
PROFILES = ("legacy", "modal")
NAMES = tuple(f"{kind}_{i}" for i in range(2) for kind in ("voltage", "circulation"))
STAMP_PATTERN = re.compile(r"Experimental complex sheet impedance: (\d+) modal edges, (\d+) legacy edges, order (\d+)")


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def axes(case):
    _, _, _, dx, dy = CASES[case]
    return tuple(np.arange(-round(extent/step), round(extent/step)+1)*step
                 for extent, step in ((2.4,dx),(2.4,dy),(12.,DZ_MM)))


def parameters(case, end_db=-140., cap_s=CAP_S, excitation="dgauss"):
    sigma, thickness, dt, dx, dy = CASES[case]
    if excitation not in ("gauss", "dgauss") or not math.isfinite(end_db) or end_db>=0 or not math.isfinite(cap_s) or cap_s<=0:
        raise ValueError("Use a finite time cap, negative energy threshold and declared source")
    grid = [len(axis) for axis in axes(case)]
    return dict(case=case, conductivity_s_m=sigma, thickness_mm=thickness,
                dt_s=dt, dx_mm=dx, dy_mm=dy, dz_mm=DZ_MM, grid=grid,
                cells=math.prod(grid), max_steps=math.ceil(cap_s/dt),
                oversampling=math.floor(1/(2*FMAX*dt))//2+1,
                end_db=end_db, threads=4, f_min_hz=FMIN, f_max_hz=FMAX, excitation=excitation)


def build(case, end_db=-140., cap_s=CAP_S, excitation="dgauss", *, fixed=True):
    from fairbeam import Simulation

    row = parameters(case,end_db,cap_s,excitation)
    sim = Simulation(FMIN,FMAX,boundaries=["PMC","PMC","PEC","PEC","PML_8","PML_8"],
                     excitation=excitation,end_criteria_db=end_db,max_timesteps=row["max_steps"])
    x,y,z = axes(case)
    for name,points in zip("xyz",(x,y,z)):
        sim.mesh.AddLine(name,points)
    sim.metal("uniform_sheet",conductivity=row["conductivity_s_m"],thickness=row["thickness_mm"]).AddBox(
        [x[0],y[0],0.],[x[-1],y[-1],0.],priority=10)
    sim.csx.AddExcitation("remote_y_field",exc_type=0,exc_val=[0,1,0]).AddBox(
        [x[0],y[0],z[18]],[x[-1],y[-1],z[18]],priority=1)
    dx,dy = row["dx_mm"],row["dy_mm"]
    for index,(px,py) in enumerate(((0.,0.),(dx,-dy))):
        # One primal Y electric edge and the surrounding dual X/Z contour.
        sim.csx.AddProbe(f"voltage_{index}",p_type=0).AddBox([px,py,0.],[px,py+dy,0.])
        sim.csx.AddProbe(f"circulation_{index}",p_type=1,norm_dir=1).AddBox(
            [px-dx/2,py+dy/2,-DZ_MM/2],[px+dx/2,py+dy/2,DZ_MM/2])
    for prop in sim.csx.GetAllProperties():
        prop.SetColor((128,128,128),alpha=prop.GetFillColor()[3])
    sim.fdtd.SetOverSampling(row["oversampling"] if fixed else 4)
    if fixed:
        sim.fdtd.SetTimeStep(row["dt_s"])
    if sim.csx.Update():
        raise ValueError("Invalid uniform sheet geometry")
    return sim,row


def exact_impedance(frequency,sigma,thickness):
    """Two-sided symmetric slab: Z = x*coth(x)/(sigma*d)."""
    x = np.sqrt(1j*2*np.pi*np.asarray(frequency,dtype=float)*MU0*sigma*thickness**2/4)
    factor = np.ones_like(x,dtype=complex)
    np.divide(x,np.tanh(x),out=factor,where=x!=0)
    return factor/(sigma*thickness)


def model_count(case):
    sigma,thickness,_,_,_ = CASES[case]
    d = float(np.float32(thickness*1e-3))
    stop = 2*np.pi*FMAX*MU0*float(np.float32(sigma))*d*d/8
    return 7 if stop<=341.71875 else 9 if stop<=768.8671875 else 0


def coefficient_table(source):
    text = (Path(source)/"FDTD/extensions/cond_sheet_parameter.h").read_text(encoding="utf-8")
    rows = {}
    for name in ("omega_stop","g","r1","r2","l1","l2"):
        match = re.search(r"\b"+name+r"\[\d+\]\s*=\s*\{([^}]+)\}",text)
        if not match:
            raise ValueError(f"Missing native coefficient array {name}")
        rows[name] = np.fromstring(match[1],sep=",")
    return rows


def modal_rows(source,count):
    text = (Path(source)/"FDTD/extensions/experimental_complex_sheet.h").read_text(encoding="utf-8")
    name = "Seven" if count==7 else "Nine"
    match = re.search(r"sheetComplex"+name+r"\[\]\s*=\s*\{(.*?)\};",text,re.S)
    if not match:
        raise ValueError("Missing modal coefficient array")
    rows = np.asarray([list(map(float,pair)) for pair in re.findall(r"\{([^,{}]+),\s*([^{}]+)\}",match[1])])
    if rows.shape!=(count,2) or np.any(rows<=0) or abs(rows[:,0].sum()-1)>1e-12:
        raise ValueError("Invalid positive modal measure")
    return rows[:,0],rows[:,1]


def stored_stamp(case,profile,source):
    """Reconstruct the stored VV, VI and scaled midpoint branch recurrence."""
    if profile not in PROFILES:
        raise ValueError("Select a declared CPU profile")
    sigma,d_mm,dt,dx,dy = CASES[case]
    d = float(np.float32(d_mm*1e-3))
    scale = float(np.float32(dy/dx))
    count = model_count(case) if profile=="modal" else 0
    if count:
        sheet_g = float(np.float32(sigma))*d
        omega0 = 8/(MU0*sheet_g*d)
        weight,tau = modal_rows(source,count)
        r = scale/(sheet_g*weight)
        l = r*tau/omega0
        a = ((2*l-dt*r)/(2*l+dt*r)).astype(np.float32).astype(float)
        rate = (1-a)/r
        background = float(np.float32(EPS0*dx*DZ_MM/dy*1e-3))
        c = float(np.float32(background+1.001*dt**2/4*np.sum(2*rate/(dt*(1+a)))))
        vv,vi = 1.,float(np.float32(dt/c))
        external = (rate*vi).astype(np.float32).astype(float)
    else:
        table = coefficient_table(source)
        sheet_g = float(np.float32(np.float32(sigma)*np.float32(d)))
        omega0 = float(np.float32(8/sheet_g/d/MU0))
        index = int(np.searchsorted(table["omega_stop"],np.float32(np.float32(2*np.pi*FMAX)/omega0),side="right"))
        r = (np.array([np.float32(table[name][index]/sheet_g) for name in ("r1","r2")],np.float32)*np.float32(scale)).astype(float)
        l = (np.array([np.float32(table[name][index]/sheet_g/omega0) for name in ("l1","l2")],np.float32)*np.float32(scale)).astype(float)
        g = float(np.float32(np.float32(sheet_g*table["g"][index])/scale))
        c = float(np.float32(dt**2/4*(16/min(l)+sum(1/l))))
        vv = float(np.float32((1-dt*g/2/c)/(1+dt*g/2/c)))
        vi = float(np.float32((dt/c)/(1+dt*g/2/c)))
        a = ((2*l-dt*r)/(2*l+dt*r)).astype(np.float32).astype(float)
        external = (dt/(l+dt*r/2)*vi).astype(np.float32).astype(float)
    rate = external/vi
    r,l = (1-a)/rate,dt*(1+a)/(2*rate)
    c,g = dt*(1+vv)/(2*vi),(1-vv)/vi
    if np.any(r<=0) or np.any(l<=0) or c<=0 or g<0:
        raise ValueError("Invalid stored sheet recurrence")
    if count and c<=background+dt**2/4*np.sum(1/l):
        raise ValueError("Stored capacitance does not satisfy the passive bound")
    return vv,vi,a,external


def stored_impedance(case,profile,source):
    """Replay the native R/L/C coefficients with float storage and the dual clock."""
    _,_,dt,dx,dy = CASES[case]
    vv,vi,a,external = stored_stamp(case,profile,source)
    rate = external/vi
    r,l = (1-a)/rate,dt*(1+a)/(2*rate)
    c,g = dt*(1+vv)/(2*vi),(1-vv)/vi
    phi = np.pi*FREQUENCIES*dt
    co,si = np.cos(phi),np.sin(phi)
    y = g*co+2j*c/dt*si+np.sum(1/(r[None,:]*co[:,None]+2j*l[None,:]/dt*si[:,None]),axis=1)
    return 1/y/float(np.float32(dy/dx))


def trace(path,dt,start,stop):
    with Path(path).open(encoding="utf-8") as stream:
        header = list(islice(stream,8))
    for label,expected in (("start",start),("stop",stop)):
        line = next((item for item in header if f"{label}-coordinates" in item),"")
        match = re.search(r"->\s*\[(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]",line)
        if not match or tuple(map(int,match.groups()))!=expected:
            raise ValueError(f"Unexpected snapped contour for {path.name}")
    values = np.loadtxt(path,comments="%",ndmin=2)
    if (values.shape[1]!=2 or values.shape[0]<100 or not np.isfinite(values).all()
            or np.max(abs(np.diff(values[:,0])/dt-1))>.01):
        raise ValueError(f"Invalid per-step trace: {path.name}")
    return values


def transform(values):
    return np.array([np.sum(values[:,1]*np.exp(-2j*np.pi*f*values[:,0])) for f in FREQUENCIES])*np.median(np.diff(values[:,0]))


def trace_pairs(case,raw):
    row = parameters(case)
    i,j,k = [n//2 for n in row["grid"]]
    for number,(ix,iy) in enumerate(((i,j),(i+1,j-1))):
        v = trace(raw/f"voltage_{number}",row["dt_s"],(ix,iy,k),(ix,iy+1,k))
        h = trace(raw/f"circulation_{number}",row["dt_s"],(ix-1,iy,k-1),(ix,iy,k))
        if len(v)!=len(h) or np.max(abs((h[:,0]-v[:,0])/row["dt_s"]-.5))>.01:
            raise ValueError("Expected the native half-step current clock")
        yield v,h


def spectrum(case,raw):
    row = parameters(case)
    spectra = []
    for v,h in trace_pairs(case,raw):
        current = transform(h)
        if np.any(abs(current)<=1e-4*np.max(abs(current))):
            raise ValueError("Insufficient local current spectrum")
        spectra.append(transform(v)/current*row["dx_mm"]/row["dy_mm"])
    return np.asarray(spectra)


def errors(observed,reference):
    return dict(resistance=float(np.max(abs(observed.real/reference.real-1))),
                reactance=float(np.max(abs(observed.imag/reference.imag-1))))


def reconstruct_circulation(voltage,vv,vi,decay,coupling):
    """Recover H circulation from V and the independent stored ADE recurrence."""
    state = np.zeros_like(decay)
    predicted = np.empty(len(voltage)-1)
    for index in range(len(predicted)):
        state = decay*state+coupling*voltage[index]
        predicted[index] = (voltage[index+1]-vv*voltage[index]+state.sum())/vi
    final_state = decay*state+coupling*voltage[-1]
    return predicted,final_state


def waveform_comparison(case,profile,raw,source):
    """Independent time-domain update test and finite-window diagnostic.

    The endpoint term is computed from V and the declared branch recurrence.
    Its harmonic comparison is diagnostic; the raw time-window gates remain
    separate.
    """
    _,_,dt,dx,dy = CASES[case]
    vv,vi,decay,coupling = stored_stamp(case,profile,source)
    reference = stored_impedance(case,profile,source)
    phase = np.pi*FREQUENCIES*dt
    z = np.exp(-2j*phase)
    rows = []
    for voltage,current in trace_pairs(case,raw):
        predicted,final_state = reconstruct_circulation(voltage[:,1],vv,vi,decay,coupling)
        peak = np.max(abs(current[:,1]))
        if peak<=0:
            raise ValueError("The local current was not excited")
        n = len(voltage)-1
        v,h = transform(voltage)/dt,transform(current)/dt
        endpoint = (np.exp(1j*phase)*voltage[0,1]-vv*np.exp(-1j*phase)*voltage[-1,1]*z**n)/vi
        endpoint += np.exp(-1j*phase)*z**n*sum(last/vi/(1-a*z) for a,last in zip(decay,final_state))
        endpoint -= current[-1,1]*np.exp(-1j*phase)*z**n
        rows.append(dict(max_residual_over_peak=float(np.max(abs(predicted-current[:-1,1]))/peak),
                         endpoint_diagnostic=errors(v/(h+endpoint)*dx/dy,reference),
                         max_endpoint_over_current=float(np.max(abs(endpoint/h)))))
    return rows


def source_hashes(source):
    return {name:sha(Path(source)/"FDTD/extensions"/name) for name in
            ("operator_ext_conductingsheet.cpp","experimental_complex_sheet.h","cond_sheet_parameter.h","experimental_sheet_corner.h")}


def acquire(out,case,profile,source,expected_sha,end_db,cap_s,excitation):
    out = Path(out).resolve()
    if out.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Store field records outside the Fairbeam checkout")
    if os.name!="nt" or sha(loaded_openems_dll())!=expected_sha.lower() or loaded_openems_dll().parent!=Path(os.environ["OPENEMS_INSTALL_PATH"]).resolve():
        raise ValueError("Select the declared isolated CPU DLL")
    sim,row = build(case,end_db,cap_s,excitation)
    out.mkdir(parents=True,exist_ok=False)
    sim.fdtd.Write2XML(str(out/"input.xml"))
    row.update(profile=profile,source=source_hashes(source),fixture_sha256=sha(__file__),runtime=runtime_identity(),
               input_sha256=sha(out/"input.xml"),openems_sha256=expected_sha.lower())
    write_json(out/"plan.json",row)
    stamps = []

    def capture_stamp(line,_emit):
        match = STAMP_PATTERN.search(line)
        if match:
            stamps.append(list(map(int,match.groups())))

    operator,_ = build(case,end_db,cap_s,excitation,fixed=False)
    setup = operator.run(str(out/"operator"),threads=4,exact=True,echo=True,engine="cpu",
                         setup_only=True,on_output_line=capture_stamp)
    stable = setup.get("timestep_s",0.)
    if setup.get("grid")!=row["grid"] or setup.get("timesteps") is not None or not 0<row["dt_s"]<=.8*stable:
        raise ValueError("Native setup did not admit the fixed clock")
    raw = out/"raw"
    sim.run(str(raw),threads=4,exact=True,echo=True,engine="cpu",dump_statistics=True,on_output_line=capture_stamp)
    run = sim.run_stats
    stats = np.loadtxt(raw/"openEMS_stats.txt",comments="%",ndmin=1)
    if (stats.shape!=(6,) or not np.isfinite(stats).all() or np.any(stats<=0) or stats[0]!=row["cells"]
            or not math.isclose(stats[1],row["dt_s"],rel_tol=1e-10) or stats[2]!=run.get("timesteps")
            or not math.isclose(stats[3],stats[1]*stats[2],rel_tol=1e-10)
            or run.get("grid")!=row["grid"] or run.get("engine")!="cpu" or run.get("threads")!=4):
        raise ValueError("Native acquisition differs from the planned grid or clock")
    energy = run.get("final_energy_db")
    if energy is None:
        energy = run.get("final_energy_bound_db")
    pulse = run.get("excitation_timesteps")
    natural = bool(run.get("converged") is True and run.get("hit_timestep_limit") is False
                   and pulse is not None and pulse<=stats[2]<row["max_steps"]
                   and energy is not None and np.isfinite(energy) and energy<=end_db)
    observed = spectrum(case,raw)
    sigma,d,_,_,_ = CASES[case]
    physical = exact_impedance(FREQUENCIES,sigma,d*1e-3)
    discrete = stored_impedance(case,profile,source)
    count = model_count(case)
    if profile=="legacy":
        if stamps:
            raise ValueError("The legacy profile unexpectedly selected the modal law")
    elif (len(stamps)!=2 or stamps[0]!=stamps[1]
          or (count and (stamps[0][0]<=0 or stamps[0][1]!=0 or stamps[0][2]!=count))
          or (not count and (stamps[0][0]!=0 or stamps[0][1]<=0 or stamps[0][2]!=2))):
        raise ValueError(f"Unexpected native modal or fallback selection: {stamps}")
    with (out/"data.npz").open("xb") as stream:
        np.savez_compressed(stream,frequencies_hz=FREQUENCIES,impedance=observed,exact=physical,discrete=discrete)
    report = dict(plan_sha256=sha(out/"plan.json"),data_sha256=sha(out/"data.npz"),
                  raw_sha256={name:sha(raw/name) for name in NAMES},natural=natural,end_db=energy,
                  steps=int(stats[2]),seconds=float(stats[4]),operator_dt_s=stable,stamp_counts=stamps,
                  physical_errors=errors(observed,physical),discrete_errors=errors(observed,discrete),
                  waveform=waveform_comparison(case,profile,raw,source))
    write_json(out/"report.json",report)
    return report


def read_case(path,source):
    path = Path(path)
    row = json.loads((path/"plan.json").read_bytes())
    report = json.loads((path/"report.json").read_bytes())
    if (row["source"]!=source_hashes(source) or row["fixture_sha256"]!=sha(__file__)
            or row["input_sha256"]!=sha(path/"input.xml") or report["plan_sha256"]!=sha(path/"plan.json")
            or report["data_sha256"]!=sha(path/"data.npz")
            or any(sha(path/"raw"/name)!=digest for name,digest in report["raw_sha256"].items())):
        raise ValueError("The retained field capture changed")
    observed = spectrum(row["case"],path/"raw")
    sigma,d,_,_,_ = CASES[row["case"]]
    physical = exact_impedance(FREQUENCIES,sigma,d*1e-3)
    discrete = stored_impedance(row["case"],row["profile"],source)
    with np.load(path/"data.npz",allow_pickle=False) as data:
        np.testing.assert_array_equal(FREQUENCIES,data["frequencies_hz"])
        np.testing.assert_array_equal(observed,data["impedance"])
        np.testing.assert_array_equal(physical,data["exact"])
        np.testing.assert_array_equal(discrete,data["discrete"])
    if report["physical_errors"]!=errors(observed,physical) or report["discrete_errors"]!=errors(observed,discrete):
        raise ValueError("The retained comparison differs from the raw traces")
    if report["waveform"]!=waveform_comparison(row["case"],row["profile"],path/"raw",source):
        raise ValueError("The retained waveform comparison changed")
    return row,report,observed


def input_signature(path,*,ignore_stop=False):
    root = ET.parse(path).getroot()
    if ignore_stop:
        root.find("FDTD").attrib.pop("endCriteria")
    for parent in root.iter():
        for child in list(parent):
            if child.tag in ("FillColor","EdgeColor"):
                parent.remove(child)
    return ET.canonicalize(ET.tostring(root,encoding="unicode"),strip_text=True)


def compare(legacy,modal,earlier,source):
    legacy,modal = Path(legacy),Path(modal)
    a,ra,za = read_case(legacy,source)
    b,rb,zb = read_case(modal,source)
    if (a["profile"]!="legacy" or b["profile"]!="modal" or a["case"]!=b["case"] or a["openems_sha256"]==b["openems_sha256"]
            or input_signature(legacy/"input.xml")!=input_signature(modal/"input.xml")):
        raise ValueError("Require distinct native builds and one physical input")
    count = model_count(a["case"])
    if not count:
        parity = all(np.array_equal(np.loadtxt(legacy/"raw"/n,comments="%"),np.loadtxt(modal/"raw"/n,comments="%")) for n in NAMES)
        return dict(case=a["case"],fallback=True,raw_exact=parity,steps_exact=ra["steps"]==rb["steps"],
                    passed=ra["natural"] and rb["natural"] and parity and ra["steps"]==rb["steps"])
    if earlier is None:
        raise ValueError("An independent time-window measurement is required")
    earlier = Path(earlier)
    c,rc,zc = read_case(earlier,source)
    if (c["profile"]!="modal" or c["case"]!=b["case"] or c["openems_sha256"]!=b["openems_sha256"] or c["end_db"]<=b["end_db"]
            or input_signature(earlier/"input.xml",ignore_stop=True)!=input_signature(modal/"input.xml",ignore_stop=True)):
        raise ValueError("Time convergence requires the same physical input and a stricter final energy gate")
    time_error = errors(zc,zb)
    passed = (ra["natural"] and rb["natural"] and rc["natural"]
              and max(ra["discrete_errors"].values())<=LIMITS["discrete"]
              and max(rb["discrete_errors"].values())<=LIMITS["discrete"]
              and max(rb["physical_errors"].values())<=LIMITS["physical"]
              and max(time_error.values())<=LIMITS["time"])
    index = int(np.flatnonzero(FREQUENCIES==10e9)[0])
    return dict(case=a["case"],modes=count,legacy=ra,modal=rb,earlier=rc,time_errors=time_error,
                legacy_10ghz=[[float(v.real),float(v.imag)] for v in za[:,index]],
                modal_10ghz=[[float(v.real),float(v.imag)] for v in zb[:,index]],limits=LIMITS,passed=passed)


def compare_update(legacy,modal,source):
    """Measure the native recurrence separately from raw spectral convergence."""
    legacy,modal = Path(legacy),Path(modal)
    a,ra,za = read_case(legacy,source)
    b,rb,zb = read_case(modal,source)
    if (a["profile"]!="legacy" or b["profile"]!="modal" or a["case"]!=b["case"] or a["openems_sha256"]==b["openems_sha256"]
            or input_signature(legacy/"input.xml")!=input_signature(modal/"input.xml")):
        raise ValueError("Require distinct native builds and one physical input")
    count = model_count(a["case"])
    sigma,d,_,_,_ = CASES[a["case"]]
    predicted_error = errors(stored_impedance(a["case"],"modal",source),exact_impedance(FREQUENCIES,sigma,d*1e-3))
    waveform_pass = all(row["max_residual_over_peak"]<=LIMITS["waveform"] for report in (ra,rb) for row in report["waveform"])
    fallback = None if count else compare(legacy,modal,None,source)
    passed = ra["natural"] and rb["natural"] and waveform_pass and (
        max(predicted_error.values())<=LIMITS["physical"] if count else fallback["passed"])
    index = int(np.flatnonzero(FREQUENCIES==10e9)[0])
    return dict(case=a["case"],modes=count,legacy=ra,modal=rb,stored_modal_physical_errors=predicted_error,
                legacy_10ghz=[[float(v.real),float(v.imag)] for v in za[:,index]],
                modal_10ghz=[[float(v.real),float(v.imag)] for v in zb[:,index]],
                fallback=fallback,waveform_limit=LIMITS["waveform"],update_regression_passed=passed,
                raw_time_convergence_complete=False)


def main(*, supervise=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("plan","acquire","compare","compare-update"))
    parser.add_argument("--case",choices=tuple(CASES),default="strip-wide")
    parser.add_argument("--profile",choices=PROFILES,default="modal")
    parser.add_argument("--end-db",type=float,default=-140.)
    parser.add_argument("--cap-s",type=float,default=CAP_S)
    parser.add_argument("--excitation",choices=("gauss","dgauss"),default="dgauss")
    parser.add_argument("--out",type=Path)
    parser.add_argument("--source",type=Path)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--legacy",type=Path)
    parser.add_argument("--modal",type=Path)
    parser.add_argument("--earlier",type=Path)
    a = parser.parse_args()
    if a.action=="plan":
        result = parameters(a.case,a.end_db,a.cap_s,a.excitation)
    elif a.action=="acquire":
        if not a.out or not a.source or not a.expected_sha256:
            parser.error("acquire requires --out, --source and --expected-sha256")
        if supervise:
            from tests.fixture_deadline import launch
            return launch("tests.sheet_impedance_fixture")
        result = acquire(a.out,a.case,a.profile,a.source,a.expected_sha256,a.end_db,a.cap_s,a.excitation)
    else:
        if not a.source or not a.legacy or not a.modal:
            parser.error("compare requires --source, --legacy and --modal")
        result = (compare(a.legacy,a.modal,a.earlier,a.source) if a.action=="compare" else
                  compare_update(a.legacy,a.modal,a.source))
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main(supervise=True)
