"""Compile the pinned Cartesian setup methods with counting callbacks, CPU only."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

REVISION = "08e15ff532a7f4cfd1d4e7164ec262f5187bf30e"
HERE = Path(__file__).resolve().parent
FILES = ("FDTD/operator_gpu.cpp", "FDTD/operator_gpu.h", "tools/useful.cpp", "openems.cpp")


def check(source, directory, patched):
    for name in FILES:
        path = directory / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(subprocess.check_output(
            ["git", "-C", str(source), "show", f"{REVISION}:{name}"]))
    if patched:
        subprocess.run(["git", "apply", str(HERE / "setup-threads.patch")], cwd=directory, check=True)
    operator, _, useful, setup = [(directory / f).read_text(encoding="utf-8") for f in FILES]
    dispatch, = [line for line in setup.splitlines() if "FDTD_Op = Operator_GPU::New(" in line]
    jobs = useful[useful.index("std::vector<unsigned int> AssignJobs2Threads("):]
    (directory / "FDTD/operator.h").write_text('#include "counting.h"\n', encoding="utf-8")
    (directory / "setup.cpp").write_text("\n".join([
        '#include "FDTD/operator_gpu.h"',
        jobs[:jobs.index("\n}")+2],
        operator[operator.index("Operator_GPU* Operator_GPU::New"):operator.index("Engine* Operator_GPU::CreateEngine")],
        'Engine* Operator_GPU::CreateEngine() { return nullptr; }',
        operator[operator.index("void Operator_GPU::ThreadRanges"):],
        "Operator_GPU* make(int m_engine, unsigned m_engine_numThreads) {",
        "constexpr int EngineType_GPU_Reference = 1; Operator_GPU* FDTD_Op;",
        dispatch, "return FDTD_Op; }",
        '#include "check.cpp"',
    ]), encoding="utf-8")
    if os.name == "nt":
        command = ["cl.exe", "/nologo", "/std:c++17", "/EHsc", f"/I{HERE}", "setup.cpp"]
        exe = "setup.exe"
    else:
        command = ["c++", "-std=c++17", "-pthread", f"-I{HERE}", "setup.cpp", "-o", "setup"]
        exe = "setup"
    subprocess.run(command, cwd=directory, check=True)
    subprocess.run([str(directory / exe), "patched" if patched else "stock"], cwd=directory, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    args = parser.parse_args()
    for candidate in (False, True):
        with tempfile.TemporaryDirectory() as tmp:
            check(args.source.resolve(strict=True), Path(tmp), candidate)
