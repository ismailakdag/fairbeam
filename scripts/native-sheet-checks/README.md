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

This checks local width selection and scaling. The end-to-end attenuation
comparison still requires stock, disabled and enabled CPU builds, both face
orders, the matched PEC controls, both grids and the independent surface-loss
reference in [#481](https://github.com/ismailakdag/fairbeam/issues/481).
