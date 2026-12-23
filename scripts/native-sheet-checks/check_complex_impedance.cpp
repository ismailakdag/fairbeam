// SPDX-License-Identifier: GPL-3.0-or-later
// Independent impedance and float-storage checks for the private sheet patch.
#include "FDTD/extensions/experimental_complex_sheet.h"

#include <algorithm>
#include <complex>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {

constexpr double pi = 3.14159265358979323846;
constexpr double mu0 = 4e-7*pi;
constexpr double eps0 = 8.85418781762e-12;
constexpr double c0 = 299792458.;

struct Material {
    const char* label;
    double sigma, thickness, maximum, dt, epsilon;
};

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

std::complex<double> exact(double omega, double sheetG, double omega0) {
    if (omega==0.) return 1./sheetG;
    auto x = std::sqrt(std::complex<double>(0.,2.*omega/omega0));
    return x/std::tanh(x)/sheetG;
}

std::complex<double> impedance(const SheetComplexModel& model, const SheetComplexStamp& stamp,
                               double omega, double dt, double lengthWidth) {
    const double phi = omega*dt/2.;
    const double vi = stamp.vi;
    const double capacitance = dt*(1.+stamp.vv)/(2.*vi);
    const double conductance = (1.-stamp.vv)/vi;
    std::complex<double> y(conductance*std::cos(phi),2.*capacitance/dt*std::sin(phi));
    for (int o=0; o<model.count; ++o) {
        const double rate = static_cast<double>(stamp.external[o])/vi;
        const double r = (1.-stamp.internal[o])/rate;
        const double l = dt*(1.+stamp.internal[o])/(2.*rate);
        require(std::isfinite(r) && r>0. && std::isfinite(l) && l>0., "nonpassive stored branch");
        y += 1./std::complex<double>(r*std::cos(phi),2.*l/dt*std::sin(phi));
    }
    return 1./y/lengthWidth;
}

} // namespace

int main() {
    const Material materials[] = {
        {"3.1", 14.5e6,35e-6,15.5e9,6.40947e-13,1.},
        {"3.2", 10.25e6,35e-6,14.5e9,3.317940732003568e-14,1.},
        {"3.5", 14.5e6,20e-6,19e9,3.19428e-14,2.2},
        {"3.7", 14.5e6,35e-6,19e9,8.841117304698564e-15,2.2},
        {"6.3", 14.5e6,35e-6,5.5e9,1.157446159967448e-12,1.},
        {"6.4", 14.5e6,35e-6,5.5e9,3.5810188697358223e-13,1.},
        {"7.7", 58e6,50.8e-6,5e9,8.269079704173534e-14,2.2},
    };
    require(SelectComplexSheetModel(0.).count==0, "zero stop must select legacy");
    require(SelectComplexSheetModel(341.71875).count==7, "seven-mode upper bound");
    require(SelectComplexSheetModel(std::nextafter(341.71875,400.)).count==9, "nine-mode lower bound");
    require(SelectComplexSheetModel(768.8671875).count==9, "nine-mode upper bound");
    require(SelectComplexSheetModel(769.).count==0, "above-range legacy control");
    require(SelectComplexSheetModel(std::numeric_limits<double>::quiet_NaN()).count==0, "bad stop control");

    int checks=0;
    for (const auto& material : materials) {
        const double sheetG = material.sigma*material.thickness;
        const double omega0 = 8./(mu0*sheetG*material.thickness);
        const double stop = 2.*pi*material.maximum/omega0;
        const auto model = SelectComplexSheetModel(stop);
        require(model.count>0, "application material is outside the experimental range");
        double weight=0.;
        for (int o=0; o<model.count; ++o) {
            require(model.modes[o].weight>0. && model.modes[o].tau>0., "nonpositive mode");
            weight += model.modes[o].weight;
        }
        require(std::abs(weight-1.)<1e-12, "incorrect DC modal limit");
        double resistanceError=0., reactanceError=0., minimumMargin=1.;
        for (double widthLength : {0.001,1.,1000.}) for (double depthRatio : {1.05,3.,6.}) {
            const double depth = depthRatio*c0*material.dt/std::sqrt(material.epsilon);
            const float background = static_cast<float>(eps0*material.epsilon*depth*widthLength);
            SheetComplexStamp stamp;
            require(MakeComplexSheetStamp(model,material.dt,sheetG,omega0,1./widthLength,background,0.f,stamp),
                    "the original-clock passive stamp was rejected");
            const double vi = stamp.vi;
            const double storedC = material.dt*(1.+stamp.vv)/(2.*vi);
            double inverseL=0.;
            for (int o=0; o<model.count; ++o) {
                require(stamp.internal[o]>-1.f && stamp.internal[o]<1.f && stamp.external[o]>0.f,
                        "unstable or nonpassive stored branch");
                inverseL += 2.*static_cast<double>(stamp.external[o])/vi/(material.dt*(1.+stamp.internal[o]));
            }
            const double bound = background+material.dt*material.dt*inverseL/4.;
            require(storedC>bound, "insufficient capacitance after float storage");
            minimumMargin = std::min(minimumMargin,storedC/bound-1.);
            for (int i=0; i<=2400; ++i) {
                const double u = 1e-4*std::pow(stop/1e-4,static_cast<double>(i)/2400.);
                const auto reference = exact(u*omega0,sheetG,omega0);
                const auto value = impedance(model,stamp,u*omega0,material.dt,1./widthLength);
                resistanceError = std::max(resistanceError,std::abs(value.real()/reference.real()-1.));
                reactanceError = std::max(reactanceError,std::abs(value.imag()/reference.imag()-1.));
            }
            require(std::abs(impedance(model,stamp,0.,material.dt,1./widthLength).real()*sheetG-1.)<1e-5,
                    "incorrect stored DC resistance");
            ++checks;
        }
        require(resistanceError<=0.01 && reactanceError<=0.01, "original-clock impedance exceeds the declared band limit");
        std::cout << material.label << " " << model.count << " modes, R/X max "
                  << 100*resistanceError << "% / " << 100*reactanceError << "%, passive margin "
                  << 100*minimumMargin << "%\n";
    }
    std::cout << checks << " original-clock stored-coefficient controls passed.\n";
}
