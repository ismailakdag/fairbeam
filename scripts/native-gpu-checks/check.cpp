#include <algorithm>
int main(int argc, char** argv) {
    if (argc != 2) return 1;
    const bool patched = std::string(argv[1]) == "patched";
    for (int backend : {0, 1}) {
        for (unsigned lines : {3u, 45u}) {
            for (unsigned request : {0u, 1u, 4u, 64u}) {
                std::unique_ptr<Operator_GPU> op(make(backend, request));
                if (op->GetBackendName() != (backend ? "reference" : "auto")) return 2;
                op->numLines[0] = lines;
                Operator& setup = *op;
                if (!setup.Calc_EC() || !setup.CalcPEC()) return 3;
                const unsigned expected = std::min(lines, patched && request
                    ? std::min(AvailableCPUs(), request) : AvailableCPUs());
                cout << argv[1] << " " << op->GetBackendName() << " x=" << lines
                     << " requested=" << request << " material=" << op->material.load()
                     << " PEC=" << op->metal.load() << endl;
                if (op->material != expected || op->metal != expected) return 4;
                for (auto& pass : op->seen)
                    for (unsigned x = 0; x < lines; ++x)
                        if (pass[x] != 1) return 5;
            }
        }
    }
}
