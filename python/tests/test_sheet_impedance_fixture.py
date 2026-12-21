import math
from pathlib import Path
import tempfile
import unittest

import numpy as np

from tests import sheet_impedance_fixture as fixture


class SheetImpedanceFixtureTest(unittest.TestCase):
    def test_symmetric_slab_limits(self):
        sigma,thickness = 14.5e6,35e-6
        self.assertAlmostEqual(fixture.exact_impedance(0.,sigma,thickness).real,1/(sigma*thickness))
        f = 1e12
        surface = (1+1j)*math.sqrt(math.pi*f*fixture.MU0/sigma)/2
        np.testing.assert_allclose(fixture.exact_impedance(f,sigma,thickness),surface,rtol=1e-10)

    def test_plans_and_modes(self):
        for case in fixture.CASES:
            row = fixture.parameters(case)
            self.assertEqual(row["cells"],19825)
            self.assertEqual(row["threads"],4)
            self.assertLess(row["dt_s"],min(row["dx_mm"],row["dy_mm"])*1e-3/299792458.)
            self.assertEqual(fixture.model_count(case),0 if case=="above-range" else 9 if case=="nine-branch" else 7)
        with self.assertRaises(ValueError):
            fixture.parameters("strip-wide",end_db=0.)

    def test_fourier_uses_actual_staggered_clock(self):
        dt = 1e-12
        f = 10e9
        v = np.arange(1000)*dt
        h = v+dt/2
        voltage = np.column_stack((v,np.cos(2*np.pi*f*v)))
        current = np.column_stack((h,np.cos(2*np.pi*f*h)))
        index = int(np.flatnonzero(fixture.FREQUENCIES==f)[0])
        self.assertAlmostEqual(fixture.transform(voltage)[index]/fixture.transform(current)[index],1.+0j,places=11)

    def test_stored_midpoint_replay(self):
        voltage = np.array([0.,1.,0.])
        predicted,terminal = fixture.reconstruct_circulation(voltage,.7,.1,np.array([.5]),np.array([.2]))
        np.testing.assert_allclose(predicted,[10.,-5.],atol=1e-14)
        np.testing.assert_allclose(terminal,[.1],atol=1e-14)

    def test_probe_indices_and_clock_are_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"probe"
            dt = 1e-12
            data = np.column_stack((np.arange(200)*dt,np.ones(200)))
            np.savetxt(path,data,header="start-coordinates: (0,0,0) m -> [1,2,3]\nstop-coordinates: (0,0,0) m -> [1,3,3]",comments="% ")
            np.testing.assert_array_equal(fixture.trace(path,dt,(1,2,3),(1,3,3)),data)
            with self.assertRaises(ValueError):
                fixture.trace(path,dt,(1,2,2),(1,3,3))
            with self.assertRaises(ValueError):
                fixture.trace(path,dt*2,(1,2,3),(1,3,3))

    def test_line_controls_share_mesh_clock_and_backing(self):
        from tests import sheet_impedance_line_fixture as line

        plans = []
        for kind in line.KINDS:
            sim,plan = line.build(8,kind)
            self.assertEqual(len(sim.csx.GetPropertiesByName("strip_opaque_core")),0 if kind=="pec" else 1)
            plans.append(plan)
        for plan in plans[1:]:
            for key in ("grid","cells","dt_s","steps","end_db","threads"):
                self.assertEqual(plan[key],plans[0][key])


if __name__ == "__main__":
    unittest.main()
