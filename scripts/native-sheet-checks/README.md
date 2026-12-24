# Experimental Cartesian sheet corners (#481)

Use a separate CPU research checkout of SeanMollet/openEMS at
`08e15ff532a7f4cfd1d4e7164ec262f5187bf30e`. The patch is off by default and
changes no managed package. Do not combine it with other native experiments.

From the Fairbeam root in an x64 MSVC developer shell, set `$src` to that
clean checkout, `$stage` to an SDK containing compatible openEMS headers,
CSXCAD headers, import library and DLLs, `$boost` to the Boost include root,
and `$out` to a new external build directory.

```powershell
$patch = (Resolve-Path scripts/native-sheet-checks/corners.patch).Path
git -C $src apply --check $patch
git -C $src apply $patch
$env:Path = "$stage;" + $env:Path
$opts = @('/nologo','/std:c++17','/EHsc','/MD','/DBOOST_ALL_NO_LIB',
          "/I$src","/I$stage/include/CSXCAD","/I$boost","/I$stage/include/openEMS")
$file = "$src/FDTD/extensions/operator_ext_conductingsheet.cpp"
cl.exe @opts /c $file "/Fo$out/disabled.obj"
cl.exe @opts /c /DOPENEMS_EXPERIMENTAL_SHEET_CORNERS $file "/Fo$out/enabled.obj"
cl.exe @opts scripts/native-sheet-checks/check_corner.cpp "/Fo$out/check.obj" "/Fe$out/check.exe" /link "/LIBPATH:$stage/lib" CSXCAD.lib
& "$out/check.exe"
```

For an omitted-option control, preprocess the same translation unit with
`cl.exe @opts /EP /P $file "/Fi$out/disabled.i"` before and after applying
the patch. Keep the first output separately. Compare all nonblank lines.

The harness uses CSXCAD's priority selector with both face orders and a small
nonuniform Cartesian grid. Each of four axial edges spans 2 mm. A 1 V drop
and 2 S per square give a surface current density of 1000 A/m. Integrating
over 2 mm and 0.5 mm gives 2 A and 0.5 A in parallel. Adjacent unused cells
are deliberately different sizes. The paired width replaces the stock
single-face width and its edge factor only when both complete orthogonal
half strips are present. Other materials, unequal priorities, partial cells,
overlaps, transformed primitives and cylindrical coordinates stay on the
original path. The existing boundary exclusion happens before the new lookup.

This checks local width selection and scaling. The full-field regression
below exercises stock, disabled and enabled CPU builds, both face orders,
matched PEC controls, two grids and the independent loss reference from
[#481](https://github.com/ismailakdag/fairbeam/issues/481).

## Full-field stripline regression

The stripline corner `run` command and both sheet impedance `acquire` commands
use a single supervised worker with a 1,800 second deadline including setup
and suspend. Retain timed-out records separately and exclude them from
comparisons. Replay historical records with the exact source that wrote them.
The original corner and impedance fixtures are in commits `8193d0f` and
`254cdae` respectively. The readers verify fixture hashes.

The CPU field fixture in `python/tests/stripline_corner_fixture.py` uses a finite
rectangular strip, lossless dielectric, ideal ground planes and an ideal metal
core shared by the PEC and conducting-sheet strip controls (Example 3.5).
The horizontal-first and vertical-first variants change only the four
equal-priority sheet declarations. A single-plane strip and a rectangular
strip with unequal face priorities separately exercise the fallback path.

The two grids have 329,868 and 777,504 native cells, with common time steps of
45.03 and 31.9428 fs respectively. Use four CPU threads, the same 24 ns maximum
physical time, and the native energy stop of -70 dB. Both spectrum fits use
the same 41 frequencies from 9.9 to 10.1 GHz. They subtract the matched PEC
complex propagation constant before comparing attenuation and phase.

### Matched CPU builds on Windows

Use the unmodified pinned source revision from the first section, an x64 MSVC
developer shell, a compatible CSXCAD/fparser SDK, and the dependencies in
`scripts/native-cpu/vcpkg.json`. The isolated builds below share those
dependencies. Configure each with the same compiler and SDK. The enabled
profile adds the single compile-time definition. Each profile has its own
external runtime prefix.

Set these variables from the Fairbeam root.

- `$out` to an empty external research directory.
- `$src` to the clean pinned openEMS checkout.
- `$sdk` to the CSXCAD/fparser SDK root (include, lib, bin).
- `$installed` and `$toolchain` to the installed vcpkg tree and its CMake
  toolchain file.

```powershell
$patch = (Resolve-Path scripts/native-sheet-checks/corners.patch).Path
$overlay = (Resolve-Path scripts/native-cpu/triplets).Path
$triplet = 'x64-windows-cpu-study'
$dep = Join-Path $installed $triplet
$revision = '08e15ff532a7f4cfd1d4e7164ec262f5187bf30e'
$flags = '/MD /O2 /Ob2 /DNDEBUG /fp:precise'
foreach ($profile in 'stock','disabled','enabled') {
    $tree = Join-Path $out "source-$profile"
    $build = Join-Path $out "build-$profile"
    $stage = Join-Path $out "stage-$profile"
    $runtime = Join-Path $out "runtime-$profile"
    git -C $src -c core.autocrlf=false worktree add --detach $tree $revision
    if ($LASTEXITCODE) { throw 'Source checkout failed' }
    if ($profile -ne 'stock') {
        git -C $tree apply --check $patch
        if ($LASTEXITCODE) { throw 'Patch admission failed' }
        git -C $tree apply $patch
        if ($LASTEXITCODE) { throw 'Patch application failed' }
    }
    $cxx = $flags
    if ($profile -eq 'enabled') {
        $cxx += ' /DOPENEMS_EXPERIMENTAL_SHEET_CORNERS'
    }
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
```

Save `compile_commands.json` from each build and verify the conducting-sheet
translation unit's definition before labeling a profile. The fixture records
the declared profile and binary fingerprints, checks the loaded DLL paths on
Windows, and verifies the reported native grid and stable time step.

Run serially from `python/` in the Fairbeam environment. Keep the output
root outside the repository and use fresh case directories.

```powershell
$originalPath = $env:Path
$originalOpenEMS = $env:OPENEMS_INSTALL_PATH
$originalCSXCAD = $env:CSXCAD_INSTALL_PATH
$results = Join-Path $out 'results'
python -m unittest tests.test_cartesian_sheet_corners -v
if ($LASTEXITCODE) { throw 'Geometry tests failed' }
try {
    foreach ($profile in 'stock','disabled','enabled') {
        $root = Join-Path $results $profile
        $runtime = Join-Path $out "runtime-$profile"
        $env:OPENEMS_INSTALL_PATH = $runtime
        $env:CSXCAD_INSTALL_PATH = $runtime
        $env:Path = "$runtime;$originalPath"
        foreach ($n in 8,16) {
            $cases = @('pec','horizontal-first','vertical-first')
            if ($n -eq 8 -and $profile -ne 'stock') {
                $cases += @('single-sheet','different-priority')
            }
            foreach ($case in $cases) {
                python -m tests.stripline_corner_fixture run --profile $profile --mesh $n --variant $case --out "$root/n$n/$case"
                if ($LASTEXITCODE) { throw "Incomplete field case $profile n$n $case" }
            }
            if ($profile -eq 'enabled') {
                python -m tests.stripline_corner_fixture compare --mesh $n --out $root --require-order-independent
            } else {
                python -m tests.stripline_corner_fixture compare --mesh $n --out $root
            }
            if ($LASTEXITCODE) { throw 'Order comparison failed' }
        }
    }
    foreach ($n in 8,16) {
        foreach ($case in 'pec','horizontal-first','vertical-first') {
            python -m tests.stripline_corner_fixture parity --out "$results/stock/n$n/$case" --other "$results/disabled/n$n/$case"
            if ($LASTEXITCODE) { throw 'Disabled build parity failed' }
        }
        $controls = @('pec')
        if ($n -eq 8) { $controls += @('single-sheet','different-priority') }
        foreach ($case in $controls) {
            python -m tests.stripline_corner_fixture parity --out "$results/disabled/n$n/$case" --other "$results/enabled/n$n/$case"
            if ($LASTEXITCODE) { throw 'Fallback parity failed' }
        }
    }
} finally {
    $env:Path = $originalPath
    $env:OPENEMS_INSTALL_PATH = $originalOpenEMS
    $env:CSXCAD_INSTALL_PATH = $originalCSXCAD
}
```

The order criterion is a maximum absolute attenuation difference of
1e-6 Np/m over both fits and the full frequency band, with every source
naturally stopped. The comparison also measures complex phase differences
and equality of all 54 stored numeric probe arrays. Parity compares the raw
arrays, reconstructed spectra and step counts of the paired configurations.

### Independent conductor-loss reference

From the Fairbeam root, run the separate calculation with NumPy and SciPy
available. It uses a two-dimensional finite-volume formulation, unit
longitudinal voltage gradient and integrated conductivity on a skin-depth
resolved quadrant. Subtract the PEC series impedance on the same cross
section, then divide by 2Z0 to obtain the first-order complex propagation
increment. The planar slab check uses the analytic skin-effect impedance
with finite thickness. The script compares 8 and 16 cells per skin depth as
well as a doubled transverse boundary. These are independent
magnetoquasistatic estimates of physical copper; the FDTD conducting-sheet
surrogate's added phase and mesh/boundary sensitivity require separate
assessment.

```powershell
python scripts/native-sheet-checks/loss_reference.py --out "$out/independent-loss.json" --fields "$results"
```

### Measured results

Windows, MSVC 14.44.35207, SDK 10.0.26100.0. All 22 acquisitions
stopped naturally after excitation (25,696–55,964 steps).
The pinned fork's periodic energy output gives a terminal upper bound of
-70 dB for these successful runs. One final-step progress sample was
-70.32 dB. The table lists two independent propagation fits at 10 GHz.

| Mesh | Build | Horizontal alpha (Np/m) | Vertical alpha (Np/m) | Band max alpha order difference (Np/m) |
| --- | --- | ---: | ---: | ---: |
| n8 | stock | 0.108802335 / 0.108556128 | 0.151284820 / 0.151134816 | 0.0427696083 |
| n8 | disabled | 0.108802335 / 0.108556128 | 0.151284820 / 0.151134816 | 0.0427696083 |
| n8 | enabled | 0.094744027 / 0.094551169 | 0.094744027 / 0.094551169 | 0 |
| n16 | stock | 0.121601924 / 0.121469420 | 0.131305800 / 0.131223800 | 0.00979630213 |
| n16 | disabled | 0.121601924 / 0.121469420 | 0.131305800 / 0.131223800 | 0.00979630213 |
| n16 | enabled | 0.096701158 / 0.096657362 | 0.096701158 / 0.096657362 | 0 |

The maximum phase order difference across the same band was
0.033191283 rad/m (n8) and 0.008705045 rad/m (n16) with the stock
and disabled builds. Both enabled order differences are zero.
The enabled pair matches in all 54 raw numeric probe arrays at
each mesh. Stock/disabled parity covers 324 arrays. Disabled/enabled
PEC and fallback parity covers 216 arrays. All corresponding
reconstructed spectra and step counts match.

The independent finite-copper strip comparison at 10 GHz gives
0.096181416 Np/m and 0.096534995 rad/m conductor-added phase.
The enabled n16 field fits give 0.096701158 and 0.096657362 Np/m
(+0.540% and +0.495%), with phase 0.067721792 and 0.067676888 rad/m
(-29.847% and -29.894%). The largest n8-to-n16 field differences
over the whole band are 2.181% in attenuation and 3.498% in
conductor-added phase. These measurements establish the fixed-grid
face-order regression. The absolute material comparison remains
unqualified pending the mesh, boundary and constitutive checks.
