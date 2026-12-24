# Experimental passive complex sheet impedance (#484)

The native two-branch sheet table approximates the real part of the
conducting-slab impedance. A separate passive modal approximation can preserve
its reactive part, which contributes to propagation phase and resonator
frequency. The experiment uses two CPU builds of the pinned
`08e15ff532a7f4cfd1d4e7164ec262f5187bf30e` source. Both include the Cartesian
corner experiment. The complex-sheet code is enabled by the additional
compile definition `OPENEMS_EXPERIMENTAL_COMPLEX_SHEET`.

## Constitutive reference

For a symmetric conducting slab of thickness `d` and conductivity `sigma`,
let `x² = j*omega*mu0*sigma*d²/4` and `omega0 = 8/(mu0*sigma*d²)`.
The impedance per square is `x/(sigma*d*tanh(x))`. The normalized admittance
has the positive modal expansion

```
g_n = 8/(pi²*(2*n+1)²)
Y/(sigma*d) = sum(g_n/(1+j*omega/omega0*g_n))
```

The seven-mode model keeps the first exact term and represents the remaining
positive measure with six quadrature nodes. The nine-mode model retains the
first three exact terms. The nodes and weights match the first twelve tail
moments `sum(g_n^(k+1))`. The approximation covers normalized stops through
341.71875 and 768.8671875 respectively. Each mode corresponds to a positive
series R/L branch in parallel. The existing Cartesian edge geometry determines
the length-to-width scaling.

The auxiliary electric capacitance retains the original grid capacitance and
adds `1.001*dt²/4*sum(1/L_effective)`. The effective inductance comes from the
stored midpoint recurrence. For the passive staggered update, the sufficient
added-capacitance bound follows from positivity of the modified energy
`(vᵀ C v + iᵀ L i - dt*vᵀ B i)/2`, assuming the original grid satisfies its
CFL condition. The native stamp checks the bound again after float storage.
Cartesian nondispersive geometry within the declared normalized range is the
initial experimental scope. Cylindrical or dispersive models, overlapping
lumped-element selections, and unsupported or unrepresentable stamps follow
the legacy coefficient path. The source reports how many edges use each path.

## Reproduce the two CPU builds

Use an x64 MSVC developer shell. Set `$src` to a clean openEMS checkout,
`$out` to a fresh external experiment directory, `$installed` to the existing
vcpkg installed directory, `$toolchain` to its CMake toolchain file, and `$sdk`
to a matching CPU CSXCAD/fparser installation. The existing
`scripts/native-cpu/triplets` overlay provides the study triplet. From the
Fairbeam root, prepare the source and build both profiles.

```powershell
$revision = '08e15ff532a7f4cfd1d4e7164ec262f5187bf30e'
$tree = Join-Path $out 'source'
$corner = (Resolve-Path scripts/native-sheet-checks/corners.patch).Path
$complex = (Resolve-Path scripts/native-sheet-checks/complex-impedance.patch).Path
$overlay = (Resolve-Path scripts/native-cpu/triplets).Path
$triplet = 'x64-windows-cpu-study'
$dep = Join-Path $installed $triplet
git -C $src -c core.autocrlf=false worktree add --detach $tree $revision
if ($LASTEXITCODE) { throw 'Source checkout failed' }
foreach ($patch in $corner,$complex) {
    git -C $tree apply --check $patch
    if ($LASTEXITCODE) { throw 'Patch admission failed' }
    git -C $tree apply $patch
    if ($LASTEXITCODE) { throw 'Patch application failed' }
}
$flags = '/MD /O2 /Ob2 /DNDEBUG /fp:precise'
foreach ($profile in 'legacy','modal') {
    $build = Join-Path $out "build-$profile"
    $stage = Join-Path $out "stage-$profile"
    $runtime = Join-Path $out "runtime-$profile"
    $cxx = "$flags /DOPENEMS_EXPERIMENTAL_SHEET_CORNERS"
    if ($profile -eq 'modal') { $cxx += ' /DOPENEMS_EXPERIMENTAL_COMPLEX_SHEET' }
    $defs = @(
        '-DCMAKE_BUILD_TYPE=Release','-DCMAKE_WINDOWS_EXPORT_ALL_SYMBOLS=ON',
        '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON',"-DCMAKE_INSTALL_PREFIX=$stage",
        "-DCMAKE_C_FLAGS_RELEASE=$flags","-DCMAKE_CXX_FLAGS_RELEASE=$cxx",
        "-DCMAKE_TOOLCHAIN_FILE=$toolchain",'-DVCPKG_MANIFEST_MODE=OFF',
        '-DVCPKG_APPLOCAL_DEPS=OFF',"-DVCPKG_INSTALLED_DIR=$installed",
        "-DVCPKG_TARGET_TRIPLET=$triplet",'-DVCPKG_HOST_TRIPLET=x64-windows',
        "-DVCPKG_OVERLAY_TRIPLETS=$overlay",'-DCMAKE_FIND_USE_PACKAGE_REGISTRY=FALSE',
        '-DCMAKE_FIND_USE_SYSTEM_PACKAGE_REGISTRY=FALSE',
        "-DCMAKE_PREFIX_PATH=$dep;$sdk","-DTinyXML_ROOT_DIR=$dep","-DHDF5_ROOT=$dep",
        "-DBoost_DIR=$dep/share/boost","-DVTK_DIR=$dep/share/vtk","-DCGAL_DIR=$dep/share/cgal",
        '-DBoost_USE_STATIC_LIBS=OFF','-DBoost_USE_STATIC_RUNTIME=OFF',
        '-DENABLE_CUDA=OFF','-DENABLE_FLUSH_TO_ZERO=ON',"-DCSXCAD_ROOT_DIR=$sdk",
        "-DFPARSER_ROOT_DIR=$sdk","-DCSXCAD_INCLUDE_DIR=$sdk/include/CSXCAD",
        "-DCSXCAD_LIBRARIES=$sdk/lib/CSXCAD.lib","-Dfparser_LIBRARIES=$sdk/lib/fparser.lib")
    cmake -S $tree -B $build -G Ninja @defs
    if ($LASTEXITCODE) { throw 'Configure failed' }
    cmake --build $build --parallel 2
    if ($LASTEXITCODE) { throw 'Build failed' }
    cmake --install $build
    if ($LASTEXITCODE) { throw 'Staging failed' }
    New-Item -ItemType Directory -Path $runtime | Out-Null
    foreach ($bin in "$dep/bin","$sdk/bin","$stage/bin") {
        foreach ($dll in Get-ChildItem -LiteralPath $bin -Filter '*.dll') {
            $target = Join-Path $runtime $dll.Name
            if (Test-Path -LiteralPath $target) {
                if ((Get-FileHash $target).Hash -ne (Get-FileHash $dll.FullName).Hash) {
                    throw "Conflicting DLL $($dll.Name)"
                }
            } else {
                Copy-Item -LiteralPath $dll.FullName -Destination $target
            }
        }
    }
    Get-FileHash "$runtime/openEMS.dll","$runtime/CSXCAD.dll"
}
cl.exe /nologo /std:c++17 /EHsc /O2 /fp:precise "/I$tree" `
    scripts/native-sheet-checks/check_complex_impedance.cpp `
    "/Fo$out/check-complex.obj" "/Fe$out/check-complex.exe"
if ($LASTEXITCODE) { throw 'Coefficient harness build failed' }
& "$out/check-complex.exe"
if ($LASTEXITCODE) { throw 'Coefficient harness failed' }
```

Keep `compile_commands.json` and the binary hashes with the run records.
The coefficient harness reconstructs R, L, C and G from the actual float
coefficients and evaluates the independent slab impedance at the original
application clocks, over three edge aspects and three dielectric depth ratios.
The table-generation check uses NumPy and SciPy in a scientific Python
environment.

```powershell
python scripts/native-sheet-checks/complex_impedance_modes.py --source $tree
```

## Interior field measurement

The Fairbeam fixture uses a 19,825-cell Cartesian vacuum domain, a planar
sheet, and a remote electric excitation. Two probes integrate one primal
electric edge and its enclosing dual magnetic-current contour. They preserve
the integer electric and half-step magnetic sampling times. Their Fourier
ratio multiplied by transverse width/edge length gives the impedance per
square, independently of the incident field amplitude. Probe header indices,
native setup clock, cell count, terminal criterion, and modal stamp counts
are checked. The two rectangular meshes provide opposite edge aspect ratios.

Run the Python fixture serially with the existing Fairbeam environment and
four solver threads. Point the native prefix at each isolated build before
starting a fresh Python process. The local update regression uses the same
finite Gaussian pulse and the -80 dB energy gate in each profile. From the
recorded electric samples, independently reconstruct every branch current and
the magnetic circulation predicted by the voltage update. Compare that
circulation with the separately recorded native current probe. The harmonic
impedance of the stored coefficients has its own physical slab comparison.

```powershell
$originalPath = $env:Path
$originalOpenEMS = $env:OPENEMS_INSTALL_PATH
$originalCSXCAD = $env:CSXCAD_INSTALL_PATH
$results = Join-Path $out 'results'
Set-Location python
python -m unittest tests.test_sheet_impedance_fixture -v
if ($LASTEXITCODE) { throw 'Fixture tests failed' }
$cases = 'strip-wide','strip-narrow','ground-wide','ground-narrow','nine-branch','above-range'
try {
    foreach ($profile in 'legacy','modal') {
        $runtime = Join-Path $out "runtime-$profile"
        $env:OPENEMS_INSTALL_PATH = $runtime
        $env:CSXCAD_INSTALL_PATH = $runtime
        $env:Path = "$runtime;$originalPath"
        $hash = (Get-FileHash "$runtime/openEMS.dll").Hash.ToLowerInvariant()
        foreach ($case in $cases) {
            python -m tests.sheet_impedance_fixture acquire --case $case --profile $profile `
                --source $tree --expected-sha256 $hash --excitation gauss --cap-s 4e-9 `
                --end-db -80 --out "$results/db80/$profile/$case"
            if ($LASTEXITCODE) { throw "Incomplete field case $profile $case" }
        }
    }
    foreach ($case in $cases) {
        $report = python -m tests.sheet_impedance_fixture compare-update --source $tree `
            --legacy "$results/db80/legacy/$case" --modal "$results/db80/modal/$case" | ConvertFrom-Json
        if ($LASTEXITCODE) { throw "Comparison failed $case" }
        $report | ConvertTo-Json -Depth 12
        if (!$report.update_regression_passed) { throw "Update regression failed $case" }
    }
} finally {
    $env:Path = $originalPath
    $env:OPENEMS_INSTALL_PATH = $originalOpenEMS
    $env:CSXCAD_INSTALL_PATH = $originalCSXCAD
    Set-Location ..
}
```

The update regression requires a maximum time-domain circulation residual
of `2e-5` relative to its peak, a 1% stored-coefficient slab comparison and
natural field termination. The above-range case checks the exact legacy
fallback. The finite-window endpoint calculation diagnoses the raw Fourier
error and preserves the original measured spectral errors in the report.

The optional raw spectral comparison uses `compare` with `--legacy`,
`--modal` and `--earlier` case directories. It requires 1% against the physical
slab impedance, 0.5% against the discrete response, and 0.5% between the two
time windows, applied separately to resistance and reactance. All three
acquisitions must reach their declared energy stop. Use the same cap and
Gaussian-derivative source with distinct terminal criteria. A separate
time-window record is necessary for this scope.

## Measured CPU results

The isolated builds used MSVC 14.44 and the pinned native source. The
coefficient executable passed 63 original-clock controls. Its largest
resistance or reactance error was 0.928409%, and its smallest relative
stored-capacitance margin above the passive bound was 0.047147%.

All twelve -80 dB acquisitions stopped naturally. Four omitted-option
controls match the original corner-enabled binary in all sixteen numeric
probe arrays and native step counts. The above-range fallback matches all
four numeric arrays and the step count between the two new binaries. Each
active local grid reports 506 modal edges, zero legacy edges and the expected
seven or nine branches. The largest measured time-domain recurrence residual
was 1.1642e-6 of peak circulation. The largest stored-coefficient physical
error in the five active field controls was 0.588402%. The raw Fourier
spectra at the initial stop retain their separate time-window errors.

| Local control at 10 GHz | Legacy R + jX (ohm/square) | Modal R + jX (ohm/square) |
| --- | ---: | ---: |
| 20 µm, wide edge | 0.02583809 + j0.01756195 | 0.02609763 + j0.02607053 |
| 20 µm, narrow edge | 0.02583808 + j0.01756196 | 0.02609760 + j0.02607054 |
| 35 µm, wide edge | 0.02601005 + j0.01637874 | 0.02606838 + j0.02608858 |
| 35 µm, narrow edge | 0.02601002 + j0.01637875 | 0.02606837 + j0.02608859 |
| Nine-branch control | 0.01297889 + j0.00834233 | 0.01304194 + j0.01303717 |
| Above-range fallback | 0.01293342 + j0.00874269 | 0.01293342 + j0.00874269 |

The zero-DC 20 µm wide-edge witness passed the independent time-window gate
with natural stops at -120 and -122.5 dB. The modal run grew from 26,336 to
50,203 steps at 31.9428 fs. The final legacy control stopped after 52,672
steps. At 10 GHz the final modal value is 0.02608712 + j0.02608917 ohm/square,
compared with 0.02608950 + j0.02608949 from the symmetric slab. Across 2–18 GHz,
the final resistance/reactance errors are 0.025375% / 0.007632% against the
physical slab and 0.003053% / 0.004737% against the discrete response. The
two modal time windows differ by at most 0.206192% / 0.298211%.

An earlier -100 dB window differed from the -120 dB result by up to 4.97835%.
The attempted -140 dB, 12 ns record reached its cap near -123.81 dB and is
retained as a failed natural-stop control. This motivated the independent
-122.5 dB witness, with the original spectral tolerances. The other local
materials have the measured update regression; their raw time-window scope
remains open.

The following commands reproduce the naturally stopped time witness after
building the two profiles. Run from `python/` with the corresponding native
prefix and SHA-256 selected as above.

```powershell
$basePath = $env:Path
$legacyRuntime = Join-Path $out 'runtime-legacy'
$modalRuntime = Join-Path $out 'runtime-modal'
$legacyHash = (Get-FileHash "$legacyRuntime/openEMS.dll").Hash.ToLowerInvariant()
$modalHash = (Get-FileHash "$modalRuntime/openEMS.dll").Hash.ToLowerInvariant()
$env:OPENEMS_INSTALL_PATH = $legacyRuntime
$env:CSXCAD_INSTALL_PATH = $legacyRuntime
$env:Path = "$legacyRuntime;$basePath"
python -m tests.sheet_impedance_fixture acquire --case strip-wide --profile legacy `
    --source $tree --expected-sha256 $legacyHash --end-db -122.5 --out "$results/db122.5/legacy/strip-wide"
$env:OPENEMS_INSTALL_PATH = $modalRuntime
$env:CSXCAD_INSTALL_PATH = $modalRuntime
$env:Path = "$modalRuntime;$basePath"
python -m tests.sheet_impedance_fixture acquire --case strip-wide --profile modal `
    --source $tree --expected-sha256 $modalHash --end-db -120 --out "$results/db120/modal/strip-wide"
python -m tests.sheet_impedance_fixture acquire --case strip-wide --profile modal `
    --source $tree --expected-sha256 $modalHash --end-db -122.5 --out "$results/db122.5/modal/strip-wide"
python -m tests.sheet_impedance_fixture compare --source $tree `
    --legacy "$results/db122.5/legacy/strip-wide" --modal "$results/db122.5/modal/strip-wide" `
    --earlier "$results/db120/modal/strip-wide"
$env:Path = $basePath
```

## Matched stripline field control

The separate finite-thickness stripline fixture uses the existing analytical
line model and its two interleaved propagation measurements, plus matched
PEC, opaque-backed lossy strip, and opaque-backed strip-and-ground controls.
The three prescribed clocks are 45.03, 30.537375 and 31.9428 fs at n8, n12 and
n16. It retains the 24 ns cap and -70 dB energy criterion.

Run the following from `python/` with each isolated DLL selected. Use fresh
output directories. The increments command rereads the three native spectra
and extracts the strip-only, incremental ground, and total complex propagation
changes.

```powershell
$previousOpenEMS = $env:OPENEMS_INSTALL_PATH
$previousCSXCAD = $env:CSXCAD_INSTALL_PATH
try {
    foreach ($profile in 'legacy','modal') {
        $runtime = Join-Path $out "runtime-$profile"
        $env:OPENEMS_INSTALL_PATH = $runtime
        $env:CSXCAD_INSTALL_PATH = $runtime
        $env:Path = "$runtime;$basePath"
        $hash = (Get-FileHash "$runtime/openEMS.dll").Hash.ToLowerInvariant()
        $line = Join-Path $results "line-$profile"
        foreach ($n in 8,12,16) {
            foreach ($kind in 'pec','backed-strip','backed') {
                python -m tests.sheet_impedance_line_fixture acquire --mesh $n --kind $kind `
                    --expected-sha256 $hash --out "$line/n$n-$kind"
                if ($LASTEXITCODE) { throw "Incomplete line field $profile n$n $kind" }
            }
            python -m tests.sheet_impedance_line_fixture increments --mesh $n --out $line
            if ($LASTEXITCODE) { throw "Incomplete line comparison $profile n$n" }
        }
    }
} finally {
    $env:Path = $basePath
    $env:OPENEMS_INSTALL_PATH = $previousOpenEMS
    $env:CSXCAD_INSTALL_PATH = $previousCSXCAD
}
```

### Independent propagation targets

The strip width is 2.655477763 mm, full ground spacing is 3.2 mm, relative
permittivity is 2.2, and conductivity is 58 MS/m. The finite strip and ground
thicknesses are 10 and 35 µm. The matched electric and magnetic cross-section
reference uses symmetry in both transverse directions. In the independent
magnetoquasistatic solve, the longitudinal potential satisfies
`-∇²u + jωμ₀σu = jωμ₀σ` in the driven strip, the homogeneous equation in the
ground and Laplace's equation in the dielectric. Ideal conductors are held
at unit strip or zero ground potential. Conductor current comes from the
integrated conductivity term, or from the boundary magnetic flux for PEC.
The first-order propagation increment is `Δγ = (Zseries - ZPEC)/(2 Z0)`.
At the finest independent cross-section resolution, the PEC impedance is
49.55475676 ohms. The three conductor increments use the same cross-section
mesh and electrical reference.

The independent reference uses 16 cells per skin depth, a nominal
near-interface spacing of 0.04109845 µm, 305 by 233 nodes in the symmetry
section, and a lateral wall at ten ground spacings. From eight to sixteen
cells per skin depth, the changes are
bounded by 0.213534% in attenuation and 0.372998% in phase for all conductor
increments. Moving the lateral wall from ten to twenty ground spacings at
eight cells per skin depth changes the respective values by at most
0.000223% and 0.002535%. The strip-only independent solver and its planar
control are described in [#483](https://github.com/ismailakdag/fairbeam/pull/483).

| Frequency (GHz) | Strip Δα + jΔβ (1/m) | Incremental ground Δα + jΔβ (1/m) | Total Δα + jΔβ (1/m) |
| ---: | ---: | ---: | ---: |
| 9.9 | 0.09569686446 + j0.09604964855 | 0.02104064295 + j0.02096340837 | 0.11673750741 + j0.11701305692 |
| 10.0 | 0.09618141596 + j0.09653499686 | 0.02114679818 + j0.02106864933 | 0.11732821414 + j0.11760364618 |
| 10.1 | 0.09666357577 + j0.09701791928 | 0.02125242672 + j0.02117336026 | 0.11791600249 + j0.11819127954 |

Compare the real and imaginary increments separately. The target gate is
3% across the three tabulated frequencies and both interleaved propagation
estimates. The mesh gate is 2% across all 41 frequency samples and both
estimates, for each successive mesh pair. An independent equal-clock
boundary control must also pass the 1% gate, and all native records must
reach their prescribed energy stop.

The following PowerShell snippet computes the target and successive-mesh
errors in percent from the checked spectra. Run it with either profile's
results directory. Rows represent strip, incremental ground and total;
columns are attenuation and phase.

```powershell
$line = Join-Path $results 'line-modal'
@'
from pathlib import Path
import sys
import numpy as np

root = Path(sys.argv[1])
target = np.array([
    [.09569686446+.09604964855j, .09618141596+.09653499686j, .09666357577+.09701791928j],
    [.02104064295+.02096340837j, .02114679818+.02106864933j, .02125242672+.02117336026j],
    [.11673750741+.11701305692j, .11732821414+.11760364618j, .11791600249+.11819127954j],
])

def delta(mesh):
    values = []
    for kind in ("pec", "backed-strip", "backed"):
        with np.load(root/f"n{mesh}-{kind}"/"data.npz", allow_pickle=False) as data:
            values.append(data["gamma"])
            np.testing.assert_array_equal(data["f"][[0, 20, 40]], [9.9e9, 10e9, 10.1e9])
    pec, strip, both = values
    return np.array([strip-pec, both-strip, both-pec])

def component_error(a, b):
    return 100*np.stack([np.max(abs(a.real/b.real-1), axis=(-2, -1)),
                         np.max(abs(a.imag/b.imag-1), axis=(-2, -1))], axis=-1)

previous = None
for mesh in (8, 12, 16):
    current = delta(mesh)
    print(f"n{mesh} target (%)", component_error(current[:, :, [0, 20, 40]], target[:, None, :]))
    if previous is not None:
        print("successive mesh (%)", component_error(previous, current))
    previous = current
'@ | python - $line
```

### Measured stripline results

The nine modal-profile captures all stopped naturally at the prescribed
-70 dB energy gate. Each PEC control matches the previously measured
corner-enabled reference in all 54 numeric probe arrays and all six
derived spectral arrays. The public fixture reproduces the nine field
and operator input pairs and all 54 spectral arrays from the measured
modal runs.

| Mesh | Cells | Clock (fs) | PEC steps / seconds | Strip steps / seconds | Strip and ground steps / seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| n8 | 329,868 | 45.0300 | 25,696 / 93.139 | 25,696 / 124.687 | 25,696 / 204.368 |
| n12 | 543,150 | 30.537375 | 37,884 / 190.740 | 42,189 / 286.224 | 42,189 / 506.675 |
| n16 | 777,504 | 31.9428 | 51,849 / 333.045 | 53,495 / 549.625 | 53,495 / 897.495 |

The previously measured reference uses the maintained corner-enabled
two-branch source. The following table gives the maximum component errors
against the fixed independent targets over 9.9, 10 and 10.1 GHz and both
propagation measurements.

| Mesh / increment | Previous α error | Modal α error | Previous β error | Modal β error |
| --- | ---: | ---: | ---: | ---: |
| n8 strip | 1.7063% | 1.1290% | 32.2903% | 0.0631% |
| n8 ground | 0.6283% | 0.7787% | 36.5810% | 1.4095% |
| n8 total | 1.3439% | 0.8034% | 33.0489% | 0.3043% |
| n12 strip | 1.6310% | 1.8527% | 29.4593% | 4.0441% |
| n12 ground | 0.3579% | 0.4928% | 36.6777% | 1.1885% |
| n12 total | 1.4015% | 1.6076% | 30.7525% | 3.5315% |
| n16 strip | 0.5521% | 0.6226% | 29.9713% | 3.1302% |
| n16 ground | 0.3309% | 0.3465% | 37.2819% | 0.9262% |
| n16 total | 0.5122% | 0.5636% | 31.2728% | 2.7115% |

For example, in the first n16 interleaved measurement at 10 GHz the
strip increment changes from 0.09670116 + j0.06772179 per meter to
0.09671818 + j0.09953028 per meter. The independent target is
0.09618142 + j0.09653500 per meter.

| Modal mesh pair / increment | Maximum α change | Maximum β change |
| --- | ---: | ---: |
| n8–n12 strip | 2.9274% | 3.9063% |
| n8–n12 ground | 0.6496% | 0.2916% |
| n8–n12 total | 2.3728% | 3.2241% |
| n12–n16 strip | 1.2737% | 0.9341% |
| n12–n16 ground | 0.2577% | 0.3925% |
| n12–n16 total | 1.0778% | 0.8182% |

The modal stamp reports 11,300 / 19,452 / 27,488 active strip edges and
40 / 48 / 52 legacy edges on the three meshes. For the combined conductor
control the corresponding counts are 51,760 / 84,144 / 116,176 active and
80 / 96 / 104 legacy edges. The legacy edges occur at the transverse
lumped-port endcap overlap. This retains the conservative overlap behavior.

The n8–n12 strip and total mesh gates fail. The n16 strip phase target
also exceeds the 3% gate at 3.1302%. The second mesh pair passes all six
component gates. An independent expanded-boundary field control has yet
to be acquired for the modal cohort. The Example 3.5 conductor scope
remains unqualified. A prospective finer mesh can test whether the
n12–n16 trend continues, followed by an equal-clock boundary control
when the target and successive-mesh gates permit it.

The n8 modal-strip compatibility control reversed the horizontal and
vertical face ordering using the fixture from #483. Both acquisitions
stopped after 25,696 steps. All 54 numeric probe arrays and all six
derived spectral arrays match exactly. The additional vertical-first
field took 121.94 seconds.

For an independent repetition, use the Python checkout of #483 with the
same modal DLL selected and run its existing order-control fixture.

```powershell
$env:OPENEMS_INSTALL_PATH = $modalRuntime
$env:CSXCAD_INSTALL_PATH = $modalRuntime
$env:Path = "$modalRuntime;$basePath"
$order = Join-Path $results 'line-modal-order'
foreach ($variant in 'pec','horizontal-first','vertical-first') {
    python -m tests.stripline_corner_fixture run --mesh 8 --variant $variant `
        --profile enabled --out "$order/n8/$variant"
    if ($LASTEXITCODE) { throw "Incomplete order control $variant" }
}
python -m tests.stripline_corner_fixture compare --mesh 8 --out $order --require-order-independent
if ($LASTEXITCODE) { throw 'Order regression failed' }
$env:Path = $basePath
```
