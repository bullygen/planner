// L3: spacecraft/svlbi. Ресурсные балансы КА; antennaarray это ядро не вызывает.
// Физические балансы одного интервала с постоянными входами, единицы SI/Ah.
// Не содержит модели моментов приводов: момент поступает из SOAP telemetry.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <vector>

namespace py = pybind11;

void require_finite(double value) {
    // NaN не должен превращать нарушение hard bound в ложное разрешение.
    if (!std::isfinite(value)) throw std::invalid_argument("Физический параметр не конечен");
}

py::dict battery_step(double charge, double capacity, double voltage,
                      double eta_charge, double eta_discharge,
                      double solar, double load, double dt) {
    // dQ/dt = eta_c P_surplus/(3600 V), либо −P_deficit/(3600 V eta_d).
    for (double x : {charge, capacity, voltage, eta_charge, eta_discharge, solar, load, dt}) require_finite(x);
    if (capacity <= 0 || voltage <= 0 || eta_charge <= 0 || eta_charge > 1 ||
        eta_discharge <= 0 || eta_discharge > 1 || solar < 0 || load < 0 || dt < 0)
        throw std::invalid_argument("Неверные параметры электрического баланса");
    double net = solar - load;
    double rate = (net >= 0 ? eta_charge * net : net / eta_discharge) / voltage / 3600.;
    double unconstrained = charge + dt * rate;
    py::dict result;
    result["charge_ah"] = std::min(capacity, unconstrained);
    result["charge_rate_ah_s"] = rate;
    result["curtailed_energy_j"] = std::max(0., unconstrained - capacity) * voltage * 3600. / eta_charge;
    result["unconstrained_charge_ah"] = unconstrained;
    return result;
}

double thermal_step(double initial, double heat_w, double capacity_j_k, double emissivity,
                    double area_m2, double sink_k, double dt, double tolerance_k, double max_step_s) {
    // C dT/dt = Q − epsilon sigma A (T^4 − Tsink^4), lumped gray node.
    // RK4 с удвоением шага и контролем локальной ошибки; никаких default flight coefficients.
    for (double x : {initial, heat_w, capacity_j_k, emissivity, area_m2, sink_k, dt, tolerance_k, max_step_s}) require_finite(x);
    if (initial <= 0 || capacity_j_k <= 0 || emissivity < 0 || emissivity > 1 || area_m2 < 0 ||
        sink_k < 0 || dt < 0 || tolerance_k <= 0 || max_step_s <= 0)
        throw std::invalid_argument("Неверные параметры теплового баланса");
    constexpr double sigma = 5.670374419e-8;
    auto derivative = [&](double t) {
        return (heat_w - emissivity * sigma * area_m2 * (std::pow(t, 4) - std::pow(sink_k, 4))) / capacity_j_k;
    };
    auto rk4 = [&](double t, double h) {
        double k1 = derivative(t), k2 = derivative(t + h*k1/2);
        double k3 = derivative(t + h*k2/2), k4 = derivative(t + h*k3);
        return t + h*(k1+2*k2+2*k3+k4)/6;
    };
    double t = initial, elapsed = 0., step = std::min(dt, max_step_s);
    unsigned iterations = 0;
    while (elapsed < dt) {
        if (++iterations > 1000000 || step < 1e-10) throw std::runtime_error("Тепловой интегратор не сошёлся");
        step = std::min(step, dt-elapsed);
        double coarse = rk4(t, step), refined = rk4(rk4(t, step/2), step/2);
        double error = std::abs(refined-coarse)/15.;
        if (!std::isfinite(refined) || refined <= 0 || error > tolerance_k) { step /= 2; continue; }
        t = refined;
        elapsed += step;
        if (error < tolerance_k/32) step = std::min(step*2, max_step_s);
    }
    return t;
}

py::dict storage_step(const std::vector<double>& used, const std::vector<double>& capacity,
                      const std::vector<double>& recording, const std::vector<double>& downlink, double dt) {
    // Независимые группы памяти. Link обслуживает доступные bytes; empty queue не отрицательна.
    if (used.size()!=capacity.size() || used.size()!=recording.size() || used.size()!=downlink.size() || dt<0)
        throw std::invalid_argument("Размерности групп памяти не совпадают");
    require_finite(dt);
    std::vector<double> next, sent;
    bool overflow = false;
    for (size_t i=0;i<used.size();++i) {
        for(double x : {used[i], capacity[i], recording[i], downlink[i]}) require_finite(x);
        if(used[i]<0 || capacity[i]<=0 || recording[i]<0 || downlink[i]<0)
            throw std::invalid_argument("Отрицательный объём или поток данных");
        double delivered = std::min(used[i]+recording[i]*dt, downlink[i]*dt);
        double value = used[i]+recording[i]*dt-delivered;
        next.push_back(value); sent.push_back(delivered);
        overflow = overflow || std::max(used[i],value)>capacity[i];
    }
    py::dict result;
    result["used_bytes"]=next; result["sent_bytes"]=sent; result["overflow"]=overflow;
    return result;
}

PYBIND11_MODULE(_resource_core, module) {
    module.doc()="C++ балансы батареи, групп памяти и lumped теплового узла";
    module.def("battery_step", &battery_step);
    module.def("thermal_step", &thermal_step);
    module.def("storage_step", &storage_step);
}
