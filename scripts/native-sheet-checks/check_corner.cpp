// SPDX-License-Identifier: GPL-3.0-or-later
// Compile against a private patched checkout. No propagation or runtime installation.
#include "FDTD/extensions/experimental_sheet_corner.h"
#include "CSPropConductingSheet.h"
#include <iostream>
#include "CSPrimBox.h"
#include <algorithm>
#include <cmath>
#include <stdexcept>

struct Grid {
    ContinuousStructure geometry;
    double lines[3][4] = {{-1,0,2,3}, {-8,0,4,10}, {-3,0,1,9}};
    ContinuousStructure* GetGeometryCSX() { return &geometry; }
    double GetDiscLine(int n, unsigned i) { return lines[n][i]; }
    double GetEdgeLength(int n, const unsigned* p) {
        return (lines[n][p[n]+1]-lines[n][p[n]])*1e-3;
    }
};

void require(bool ok) {
    if (!ok) throw std::runtime_error("sheet corner regression");
}

int main() {
    Grid grid;
    ContinuousStructure& cs = grid.geometry;
    cs.SetCoordInputType(CARTESIAN);
    auto property = [&]() {
        auto* p = new CSPropConductingSheet(cs.GetParameterSet());
        cs.AddProperty(p);
        return p;
    };
    auto* sheet = property();
    auto face = [&](CSProperties* p, double y0, double y1, double z0, double z1) {
        auto* box = new CSPrimBox(cs.GetParameterSet(),p);
        double coords[] = {0,2,y0,y1,z0,z1};
        for (int i=0; i<6; ++i) box->SetCoord(i,coords[i]);
        box->SetPriority(10);
        box->SetCoordInputType(CARTESIAN);
        require(box->Update());
        return box;
    };
    auto* horizontal = face(sheet,0,4,0,0);
    auto* vertical = face(sheet,0,0,0,1);
    std::vector<CSPrimitives*> faces = {horizontal,face(sheet,0,4,1,1),vertical,face(sheet,4,4,0,1)};
    for (unsigned y : {1u,2u}) for (unsigned z : {1u,2u}) {
        unsigned pos[] = {1,y,z};
        double point[] = {1,grid.lines[1][y],grid.lines[2][z]};
        auto measure = [&]() {
            CSPrimitives* chosen = nullptr;
            require(cs.GetPropertyByCoordPriority(point,faces,false,&chosen)==sheet);
            double width = SheetCornerWidth(&grid,0,pos,point,chosen,faces);
            // Independent uniform sheet-current integral. For a 1 V drop over
            // 2 mm with 2 S/square the two half strips carry 2 A and 0.5 A.
            require(std::abs(2*width/0.002-2.5)<1e-12);
            return chosen;
        };
        auto* first = measure();
        std::reverse(faces.begin(),faces.end());
        require(first!=measure());
        std::reverse(faces.begin(),faces.end());
    }
    const unsigned pos[] = {1,1,1};
    const double point[] = {1,0,0};
    auto fallback = [&](std::vector<CSPrimitives*> list) {
        require(SheetCornerWidth(&grid,0,pos,point,horizontal,list)==0);
    };
    fallback({horizontal});
    fallback({horizontal,face(property(),0,0,0,1)});
    fallback({horizontal,face(sheet,0,0,0,0.25)});
    fallback({horizontal,vertical,face(sheet,0,4,0,0)});
    fallback({horizontal,face(sheet,0,0,-3,1)});
    vertical->SetPriority(9);
    fallback(faces);
    vertical->SetPriority(10);
    cs.SetCoordInputType(CYLINDRICAL);
    fallback(faces);
    std::cout << "Four corners, both insertion orders, 2.5 A each. Fallback controls passed.\n";
}
