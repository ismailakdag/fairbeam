// Count host setup jobs and verify exact coverage without a field solver.
#include <array>
#include <atomic>
#include <iostream>
#include <memory>
#include <string>
#include <thread>
#include <vector>

using std::cerr;
using std::cout;
using std::endl;
inline unsigned AvailableCPUs() { return 20; }
struct Engine {};
struct Operator {
    unsigned numLines[3]{}, m_Nr_PEC[3]{};
    Operator* CSX = this;
    Operator* MainOp = this;
    std::atomic<unsigned> material{0}, metal{0};
    std::atomic<unsigned> seen[2][45];
    void Init() {
        for (auto& pass : seen) for (auto& count : pass) count = 0;
    }
    void SetPos(unsigned, unsigned, unsigned) {}
    void CalcPEC_Curves() {}
    virtual bool Calc_EC() = 0;
    virtual bool CalcPEC() = 0;
    void count(unsigned pass, unsigned lo, unsigned hi) {
        if (lo > hi || hi >= numLines[0]) std::abort();
        for (auto x = lo; x <= hi; ++x) ++seen[pass][x];
    }
    void Calc_EC_Range(unsigned lo, unsigned hi) {
        ++material;
        count(0, lo, hi);
    }
    void CalcPEC_Range(unsigned lo, unsigned hi, unsigned*) {
        ++metal;
        count(1, lo, hi);
    }
};
