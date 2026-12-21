"""Reproduce the positive tail quadrature used by the experimental sheet patch."""

import argparse
from decimal import Decimal, localcontext
from fractions import Fraction
import math
from pathlib import Path
import re

import numpy as np
from scipy.linalg import eigh


PI = Decimal("3.141592653589793238462643383279502884197169399375105820974944592307816406286")


def bernoulli(order):
    values = [Fraction(1)]
    for n in range(1,order+1):
        values.append(-sum(math.comb(n+1,k)*b for k,b in enumerate(values))/(n+1))
    return values


def modal_quadrature(slow,tail=6):
    """Keep exact slow modes and match 2*tail moments of the positive remainder."""
    numbers = bernoulli(4*tail)
    with localcontext() as context:
        context.prec = 66
        exact = [Decimal(8)/(PI*PI*Decimal((2*n+1)**2)) for n in range(slow+1)]
        scale = exact[-1]
        moments = []
        for k in range(2*tail):
            m = k+1
            # The even-zeta identity evaluates the sum over odd inverse powers.
            total = Fraction(32**m-8**m,2*math.factorial(2*m))*(-1)**(m+1)*numbers[2*m]
            remainder = Decimal(total.numerator)/Decimal(total.denominator)-sum(g**m for g in exact[:-1])
            moments.append(float(remainder/scale**k))
        slow_modes = np.asarray([float(g) for g in exact[:-1]])
    h0 = np.array([[moments[i+j] for j in range(tail)] for i in range(tail)])
    h1 = np.array([[moments[i+j+1] for j in range(tail)] for i in range(tail)])
    # Use the symmetric-definite generalized eigensolver employed to generate
    # the stored table. The higher-order moment matrices are ill-conditioned.
    nodes = eigh(h1,h0,eigvals_only=True)
    weights = np.linalg.solve(np.vander(nodes,tail,increasing=True).T,np.asarray(moments[:tail]))
    if np.any(nodes<=0) or np.any(nodes>1) or np.any(weights<=0):
        raise ValueError("The quadrature must remain positive")
    np.testing.assert_allclose([np.sum(weights*nodes**k) for k in range(2*tail)],moments,rtol=3e-10,atol=2e-15)
    result = np.column_stack((np.r_[slow_modes,weights],np.r_[slow_modes,float(scale)*nodes]))
    np.testing.assert_allclose(result[:,0].sum(),1.,atol=3e-14)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,help="Check the tables in a patched openEMS source directory")
    args = parser.parse_args()
    header = (args.source/"FDTD/extensions/experimental_complex_sheet.h").read_text(encoding="utf-8") if args.source else None
    for slow,name in ((1,"Seven"),(3,"Nine")):
        rows = modal_quadrature(slow)
        if header is not None:
            text = re.search(r"sheetComplex"+name+r"\[\]\s*=\s*\{(.*?)\};",header,re.S)
            if not text:
                raise ValueError("Missing modal coefficient array")
            stored = np.asarray([list(map(float,pair)) for pair in re.findall(r"\{([^,{}]+),\s*([^{}]+)\}",text[1])])
            # Double precision eigensolver roundoff may change the final digits.
            np.testing.assert_allclose(stored,rows,rtol=3e-7,atol=1e-12)
        print(f"{name} modes")
        for weight,tau in rows:
            print(f"    {{{weight:.17g}, {tau:.17g}}},")


if __name__=="__main__":
    main()
