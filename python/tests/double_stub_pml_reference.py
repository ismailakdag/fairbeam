"""Discrete one-axis TEM reflection reference for the fixed 5.4 absorber."""

import json
import math

import numpy as np

from tests.double_stub_absorber_fixture import LAYERS, TAPER_MM

C0 = 299792458.
MU0 = 4*np.pi*1e-7
EPS0 = 1/(MU0*C0*C0)
Z0 = math.sqrt(MU0/EPS0)
DT_S, PITCH_M, WIDTH_M = 4.51367156612454e-14, .003, .024
RETURN = 1e-6
FREQUENCIES = np.unique(np.r_[np.linspace(.25e9, 3.5e9, 66), np.linspace(4e9, 30e9, 53)])


def grading(depth):
    depth = np.asarray(depth)
    active = (depth > 0) & (depth <= WIDTH_M*(1+1e-12))
    strength = LAYERS*math.log(2.5)
    integral = -math.log(RETURN)/(2*Z0)
    damping = np.zeros_like(depth)
    damping[active] = (integral*strength/(WIDTH_M*np.expm1(strength))
                       * np.exp(strength*depth[active]/WIDTH_M))
    return damping*DT_S/(2*EPS0)


def reflection(frequencies=FREQUENCIES, *, taper=False, lossless=False):
    transition = np.asarray(TAPER_MM)*1e-3 if taper else np.array([])
    length = transition.sum()
    interior = np.r_[-length-2*PITCH_M, -length-PITCH_M, -length+np.r_[0., np.cumsum(transition)]]
    interior[-1] = 0.
    x = np.r_[interior, np.linspace(0., WIDTH_M, LAYERS+1)[1:]]
    dx = np.diff(x)
    dual = (dx[:-1]+dx[1:])/2
    electric = grading(x[1:-1])
    magnetic = grading((x[:-1]+x[1:])/2)
    if lossless:
        electric[:] = 0.
        magnetic[:] = 0.
    phase = np.pi*np.asarray(frequencies)*DT_S
    z = np.exp(1j*phase)

    def coefficient(damping, spacing):
        a = (1-damping)/(1+damping)
        b = C0*DT_S/(spacing*(1+damping))
        return z[:, None]-a*z.conj()[:, None], b

    h, bh = coefficient(magnetic, dx)
    e, be = coefficient(electric, dual)
    g, k = bh/h, e/be
    beta = 2/PITCH_M*np.arcsin(np.sin(phase)*PITCH_M/(C0*DT_S))
    # The outer PEC fixes the amplitude ratio of the discrete incident and
    # reflected waves propagated through the midpoint-damped staggered line.
    pair = np.stack((np.exp(-1j*beta[:, None]*x[:2]), np.exp(1j*beta[:, None]*x[:2])), axis=-1)
    previous, current = pair[:, 0], pair[:, 1]
    for i in range(len(x)-2):
        following = ((g[:, i]+g[:, i+1]+k[:, i])[:, None]*current
                     - g[:, i, None]*previous)/g[:, i+1, None]
        previous, current = current, following
    return -current[:, 0]/current[:, 1]


def largest_reflection_db(values):
    amplitude = abs(values)
    bands = {"low": (.25e9, 1e9), "source": (1e9, 3.5e9), "high": (4e9, 30e9)}
    return {key: float(20*np.log10(np.max(amplitude[(FREQUENCIES >= lo)&(FREQUENCIES <= hi)])))
            for key, (lo, hi) in bands.items()}


def reference():
    lossless = reflection(lossless=True)
    np.testing.assert_allclose(abs(lossless), 1., rtol=5e-10, atol=5e-10)
    return dict(lossless_pec_error=float(np.max(abs(abs(lossless)-1.))),
                original=largest_reflection_db(reflection()),
                axial_taper=largest_reflection_db(reflection(taper=True)))


if __name__ == "__main__":
    print(json.dumps(reference(), indent=2, allow_nan=False))
