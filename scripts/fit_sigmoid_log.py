#!/usr/bin/env python3
"""Подгонка сигмоиды по логу команды `sweep` старой прошивки точного ЦАП (docs/plans/dac_precision.md).

    pio device monitor | tee sweep.log      # затем в мониторе: sweep 3800 4600 2 100000 20
    python src/fit_sigmoid.py sweep.log --tau-us 10 --dt-us 20 --plot

Модель (docs/measurements.md): <m> = tanh((V - V0)/V_T).
Линеаризация atanh(<m>) = (V - V0)/V_T по точкам |<m>| < 0.9, взвешенная МНК.

Погрешность <m> на точке: sigma^2 = (1 - m^2) * k / N, где k = max(1, 2*tau/dt) —
поправка на коррелированные отсчёты. Без --tau-us считается k = 1 (оптимистично).

chi2/dof заметно больше 1 при правильно заданном tau означает, что отклик не tanh:
это отдельный результат (несимметричный, негауссов лавинный шум), а не повод
отбрасывать точки. Остатки печатаются, чтобы это было видно.
"""
import argparse
import math
import sys

import numpy as np


def read_sweep(paths):
    rows = []
    for path in paths:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.strip().split(",")
                if len(parts) != 7:
                    continue
                try:
                    code, v, vsd, drift, n, ones, m = map(float, parts)
                except ValueError:
                    continue
                rows.append((code, v, vsd, drift, n, ones, m))
    if not rows:
        sys.exit("в логе нет строк sweep (code,v_mV,v_sd_mV,v_drift_mV,n,ones,m)")
    return np.array(rows)


def fit(d, k_corr, mmax):
    v, n, m = d[:, 1], d[:, 4], d[:, 6]
    sel = np.abs(m) < mmax
    if sel.sum() < 3:
        sys.exit(f"точек с |m| < {mmax} меньше трёх: развёртка слишком грубая или не там")
    v, n, m = v[sel], n[sel], m[sel]
    sig_m = np.sqrt(np.maximum(1 - m**2, 1e-6) * k_corr / n)
    y = np.arctanh(m)
    sig_y = sig_m / (1 - m**2)
    w = 1 / sig_y**2
    A = np.vstack([v, np.ones_like(v)]).T
    cov = np.linalg.inv(A.T @ (A * w[:, None]))
    slope, icpt = cov @ (A.T @ (w * y))
    resid = (y - (slope * v + icpt)) / sig_y
    dof = max(len(v) - 2, 1)
    chi2 = float(resid @ resid) / dof
    vt = 1 / slope
    v0 = -icpt / slope
    # распространение ошибок для V_T = 1/s, V0 = -i/s
    J = np.array([[-1 / slope**2, 0.0], [icpt / slope**2, -1 / slope]])
    cv = J @ cov @ J.T
    scale = math.sqrt(max(chi2, 1.0))  # если chi2>1, честно раздуваем ошибки
    return dict(V0=v0, VT=vt, dV0=math.sqrt(cv[1, 1]) * scale, dVT=math.sqrt(cv[0, 0]) * scale,
                chi2=chi2, npts=int(sel.sum()), v=v, m=m, resid=resid)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--tau-us", type=float, default=0.0, help="время корреляции бита, мкс")
    ap.add_argument("--dt-us", type=float, default=0.0, help="шаг опроса в sweep, мкс")
    ap.add_argument("--mmax", type=float, default=0.9, help="порог |<m>| для подгонки")
    ap.add_argument("--plot", action="store_true")
    a = ap.parse_args()

    d = read_sweep(a.logs)
    k = max(1.0, 2 * a.tau_us / a.dt_us) if a.tau_us > 0 and a.dt_us > 0 else 1.0
    r = fit(d, k, a.mmax)

    steps = np.diff(np.sort(d[:, 1]))
    print(f"точек всего {len(d)}, в подгонке {r['npts']} (|m| < {a.mmax})")
    print(f"медианный шаг по измеренному напряжению {np.median(steps):.4f} мВ")
    print(f"шум измерения напряжения (медиана sd) {np.median(d[:, 2]):.4f} мВ, "
          f"макс. дрейф за точку {np.max(np.abs(d[:, 3])):.4f} мВ")
    print(f"V0  = {r['V0']:.4f} ± {r['dV0']:.4f} мВ")
    print(f"V_T = {r['VT']:.4f} ± {r['dVT']:.4f} мВ  ({100 * r['dVT'] / abs(r['VT']):.2f} %)")
    print(f"chi2/dof = {r['chi2']:.2f}  (коррекция на корреляцию k = {k:.2f})")
    if r['VT'] != 0 and np.median(steps) > abs(r['VT']) / 5:
        print("ВНИМАНИЕ: шаг больше V_T/5 — на сигмоиду мало точек, уменьшите шаг развёртки")

    if a.plot:
        import matplotlib.pyplot as plt
        fig, (ax1, ax2) = plt.subplots(2, 1, sharex=True, figsize=(7, 6))
        ax1.plot(d[:, 1], d[:, 6], ".", ms=3, label="железо")
        vv = np.linspace(d[:, 1].min(), d[:, 1].max(), 400)
        ax1.plot(vv, np.tanh((vv - r['V0']) / r['VT']), label="tanh, подгонка")
        ax1.set_ylabel("<m>")
        ax1.legend()
        ax2.plot(r['v'], r['resid'], ".", ms=3)
        ax2.axhline(0, color="k", lw=0.5)
        ax2.set_xlabel("V измеренное, мВ")
        ax2.set_ylabel("остаток / σ")
        fig.tight_layout()
        plt.show()


if __name__ == "__main__":
    main()
