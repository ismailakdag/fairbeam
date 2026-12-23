"""Independent finite-copper reference for the stripline corner field control (#481).

Requires NumPy and SciPy. All dimensions in this calculation are SI.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve


MU0 = 4e-7*math.pi
C0 = 299792458.
EPS0 = 1/(MU0*C0**2)
SIGMA = 5.8e7
EPS_R = 2.2
B = 3.2e-3
W = B*(30*math.pi/(math.sqrt(EPS_R)*50)-.441)
T = .01e-3
FREQUENCIES = (9.9e9, 10e9, 10.1e9)


def graded_grid(anchors, pitch):
    segments = []
    for lo, hi in zip(anchors[:-1], anchors[1:]):
        count = max(1, math.ceil(math.log1p((hi-lo)*.13/(2*pitch))/math.log(1.13)))
        scale = 1.13**np.arange(count)
        grid = np.r_[lo, lo+(hi-lo)*np.cumsum(np.r_[scale, scale[::-1]])/(2*scale.sum())]
        grid[-1] = hi
        segments.append(grid[:-1])
    return np.concatenate([*segments, np.asarray([anchors[-1]])])


def operators(y, z, copper):
    """Assemble the nodal finite-volume stiffness and integrated conductivity."""
    dy, dz = np.diff(y), np.diff(z)
    wy = np.diff(np.r_[y[0], (y[:-1]+y[1:])/2, y[-1]])
    wz = np.diff(np.r_[z[0], (z[:-1]+z[1:])/2, z[-1]])
    ids = np.arange(len(y)*len(z)).reshape(len(y), len(z))
    lo = np.r_[ids[:-1, :].ravel(), ids[:, :-1].ravel()]
    hi = np.r_[ids[1:, :].ravel(), ids[:, 1:].ravel()]
    weights = np.r_[(wz[None, :]/dy[:, None]).ravel(),
                     (wy[:, None]/dz[None, :]).ravel()]
    shape = (ids.size, ids.size)
    stiffness = coo_matrix((np.r_[weights, weights, -weights, -weights],
                            (np.r_[lo, hi, lo, hi], np.r_[lo, hi, hi, lo])), shape=shape).tocsr()
    quarter = SIGMA*dy[:, None]*dz[None, :]*copper/4
    mass = np.zeros(ids.shape)
    mass[:-1, :-1] += quarter
    mass[1:, :-1] += quarter
    mass[:-1, 1:] += quarter
    mass[1:, 1:] += quarter
    return stiffness, mass


def cross_section(y, z, copper, frequencies, *, mirrors=4, sidewall=True):
    """Subtract the ideal PEC series impedance from the finite strip.

    For unit longitudinal voltage gradient let u = j*omega*A_x. The strip
    solves (K + j*omega*mu0*M)u = j*omega*mu0*M*1. The PEC solution constrains
    strip nodes to one; grounded faces constrain the vector potential to zero.
    The two solves include the same external inductance.
    """
    stiffness, mass = operators(y, z, copper)
    conductor = mass.ravel() > 0
    walls = np.zeros(mass.shape, dtype=bool)
    walls[:, -1] = True
    if sidewall:
        walls[-1, :] = True
    walls = walls.ravel()
    if (walls & conductor).any():
        raise ValueError("The strip and grounded enclosure must be disjoint")
    free = ~(walls | conductor)
    potential = conductor.astype(float)
    potential[free] = spsolve(stiffness[free, :][:, free], -(stiffness@potential)[free])
    energy = mirrors*float(potential@(stiffness@potential))
    z0 = math.sqrt(EPS_R)/(C0*EPS0*EPS_R*energy)
    # Unit gradient, full cross-section flux. PEC current = energy/(j*omega*mu0).
    free = ~walls
    m = mass.ravel()[free]
    k = stiffness[free, :][:, free]
    result = []
    for frequency in frequencies:
        omega = 2*math.pi*frequency
        system = k+diags(1j*omega*MU0*m, format="csr")
        rhs = 1j*omega*MU0*m
        u = spsolve(system, rhs)
        residual = float(np.linalg.norm(system@u-rhs)/np.linalg.norm(rhs))
        current = mirrors*np.sum(m*(1-u))
        power = mirrors*np.sum(m*abs(1-u)**2)
        power_error = float(abs(current.real-power)/power)
        if residual > 2e-9 or power_error > 2e-5 or not np.isfinite(current):
            raise ValueError(f"Independent diffusion residual {residual}, power error {power_error}")
        increment = 1/current-1j*omega*MU0/energy
        gamma = increment/(2*z0)
        result.append(dict(frequency_hz=frequency, series_increment_ohm_per_m=[increment.real, increment.imag],
                           delta_gamma_per_m=[gamma.real, gamma.imag],
                           linear_residual=residual, power_relative_error=power_error))
    return dict(grid=[len(y), len(z)], z0_ohm=z0, rows=result)


def planar_control():
    frequency = FREQUENCIES[1]
    omega = 2*math.pi*frequency
    skin = math.sqrt(2/(omega*MU0*SIGMA))
    half, gap, width = 8*skin, 200*skin, 1e-3
    y = np.array([0., width])
    z = np.r_[np.linspace(0., half, 161), np.linspace(half, half+gap, 101)[1:]]
    copper = ((z[:-1]+z[1:])/2 < half)[None, :]
    row = cross_section(y, z, copper, [frequency], mirrors=2, sidewall=False)["rows"][0]
    observed = complex(*row["series_increment_ohm_per_m"])
    impedance = (1+1j)*math.sqrt(omega*MU0/(2*SIGMA))
    exact = impedance/(2*width*np.tanh((1+1j)*half/skin))
    error = float(abs(observed/exact-1))
    if error > 1e-3:
        raise ValueError(f"Uniform slab analytic control failed: {error}")
    return dict(series_increment_ohm_per_m=[observed.real, observed.imag],
                analytic_ohm_per_m=[exact.real, exact.imag], relative_complex_error=error)


def stripline(level, sidewall):
    pitch = math.sqrt(1/(math.pi*FREQUENCIES[-1]*MU0*SIGMA))/level
    y = graded_grid([0., W/2, sidewall*B], pitch)
    z = graded_grid([0., T/2, B/2], pitch)
    copper = ((y[:-1]+y[1:])/2 < W/2)[:, None] & ((z[:-1]+z[1:])/2 < T/2)[None, :]
    result = cross_section(y, z, copper, FREQUENCIES)
    result.update(cells_per_skin=level, sidewall_over_b=sidewall, pitch_m=pitch)
    return result


def field_comparisons(root, reference):
    """Compare the stored, naturally stopped field records at the reference frequencies."""
    frequency = np.array([row["frequency_hz"] for row in reference["rows"]])
    target = np.array([complex(*row["delta_gamma_per_m"]) for row in reference["rows"]])

    def read(case, profile, mesh, variant):
        plan = json.loads((case/"plan.json").read_bytes())
        report = json.loads((case/"report.json").read_bytes())
        data = (case/"data.npz").read_bytes()
        if (plan["profile"] != profile or plan["mesh"] != mesh or plan["variant"] != variant
                or not report["natural"] or report["data_sha256"] != hashlib.sha256(data).hexdigest()
                or report["plan_sha256"] != hashlib.sha256((case/"plan.json").read_bytes()).hexdigest()):
            raise ValueError(f"Expected the original naturally stopped field record: {case}")
        with np.load(case/"data.npz", allow_pickle=False) as record:
            index = [int(np.flatnonzero(record["f"] == f)[0]) for f in frequency]
            gamma = record["gamma"][:, index]
        if gamma.shape != (2, len(frequency)) or not np.isfinite(gamma).all():
            raise ValueError(f"Invalid fitted propagation constants: {case}")
        return plan, gamma

    result = {}
    for profile in ("stock", "disabled", "enabled"):
        for mesh in (8, 16):
            cohort = root/profile/f"n{mesh}"
            plan, pec = read(cohort/"pec", profile, mesh, "pec")
            for variant in ("horizontal-first", "vertical-first"):
                other, sheet = read(cohort/variant, profile, mesh, variant)
                if any(plan[k] != other[k] for k in ("grid", "dt_s", "max_steps", "runtime")):
                    raise ValueError("The field comparison requires matched PEC and sheet clocks and grids")
                delta = sheet-pec
                result[f"{profile}/n{mesh}/{variant}"] = dict(
                    alpha_np_m=delta.real.tolist(), phase_rad_m=delta.imag.tolist(),
                    alpha_error_percent=(100*(delta.real/target.real-1)).tolist(),
                    phase_error_percent=(100*(delta.imag/target.imag-1)).tolist())
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--fields", type=Path, help="paired field results root from the CPU fixture")
    args = p.parse_args()
    control = planar_control()
    coarse, fine, exterior = stripline(8, 10), stripline(16, 10), stripline(8, 20)

    def comparison(a, b):
        x, y = (np.array([row["delta_gamma_per_m"] for row in case["rows"]]) for case in (a, b))
        return (100*np.max(abs(x/y-1), axis=0)).tolist()

    result = dict(planar_control=control, meshes=[coarse, fine], exterior=exterior,
                  geometry_m=dict(ground_spacing=B, strip_width=W, strip_thickness=T),
                  relative_permittivity=EPS_R, conductivity_s_per_m=SIGMA,
                  mesh_alpha_phase_percent=comparison(coarse, fine),
                  sidewall_alpha_phase_percent=comparison(exterior, coarse),
                  native_steps_started=0)
    if args.fields:
        result["field_comparisons"] = field_comparisons(args.fields.resolve(strict=True), fine)
    out = args.out.resolve()
    if out.is_relative_to(Path(__file__).resolve().parents[2]):
        p.error("Keep the numerical record outside the Fairbeam checkout")
    with out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
