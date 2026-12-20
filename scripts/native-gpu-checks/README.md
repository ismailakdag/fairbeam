# Cartesian GPU host setup (#474)

From a Visual Studio x64 developer shell (or with a C++17 compiler on Linux),
point the following at an openEMS Git repository containing the managed
[revision](https://github.com/SeanMollet/openEMS/commit/08e15ff532a7f4cfd1d4e7164ec262f5187bf30e).

```sh
python scripts/native-gpu-checks/check_setup_threads.py --source path/to/openEMS
```

The test reads the original blobs into temporary folders. It compiles the factory
dispatch, partitioner and both setup loops before and after applying
`setup-threads.patch`. The callbacks count work on a simulated 20-processor
host, checking both job counts and exact x-line coverage. A positive request
caps setup parallelism. Zero keeps automatic selection. This does not limit
GPU kernel parallelism.

Use a separate source tree to experiment with the patch. Do not layer it onto
the hash-checked CPW study. No managed binaries change here. Actual package
qualification still requires a rebuilt operator, a native thread trace and a
field comparison with stock at the same input and clock.
