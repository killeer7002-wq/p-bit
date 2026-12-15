#!/usr/bin/env python3
"""Анализ прогона measure: сигмоида, τ, времена пребывания, PCNT, корреляции, когерентность, дрейф, графики.

    python3 -m pbit analyze <папка>       (обычный путь)
    python3 -m pbit.analysis.single <папка> [--fig <папка для графиков>]
"""
import argparse, json, os
import numpy as np
from scipy.optimize import curve_fit
from scipy.special import erf
import matplotlib, logging
logging.getLogger("matplotlib").setLevel(logging.ERROR)
matplotlib.use("Agg")
import matplotlib.pyplot as plt

F_CPU = 240e6
MV_PER_CODE = 3300 / 255          # номинал ЦАП ESP32, без калибровки
COL = {"A": "#2563eb", "B": "#dc2626"}


def L(d, n):
    p = os.path.join(d, n + ".json")
    return json.load(open(p)) if os.path.exists(p) else None


def tanh_p(c, c0, vt):            # P(выход=1); выход инвертирует: больше код -> меньше единиц
    return 0.5 * (1 - np.tanh((c - c0) / vt))


def erf_p(c, c0, s):
    return 0.5 * (1 - erf((c - c0) / (np.sqrt(2) * s)))


def fit_sig(codes, p, N, neff_fac):
    sig = np.sqrt(np.clip(p * (1 - p), 1 / N, None) * neff_fac / N)
    m = (p > 0.002) & (p < 0.998)
    res = {}
    span = codes[np.argmin(abs(p - .2))] - codes[np.argmin(abs(p - .8))]
    for name, f, g in [("tanh", tanh_p, abs(span) / 1.4), ("erf", erf_p, abs(span) / 1.7)]:
        popt, pcov = curve_fit(f, codes, p, p0=[codes[np.argmin(abs(p - .5))], g], sigma=sig, absolute_sigma=True)
        r = (p - f(codes, *popt)) / sig
        res[name] = dict(c0=popt[0], w=popt[1], dc0=np.sqrt(pcov[0, 0]), dw=np.sqrt(pcov[1, 1]),
                         chi2=float(np.sum(r[m] ** 2)), ndf=int(m.sum() - 2))
    return res


def autocorr(x, kmax):
    x = x.astype(float) - x.mean()
    n = len(x)
    f = np.fft.rfft(x, 2 * n)
    ac = np.fft.irfft(f * np.conj(f))[:kmax] / (np.arange(n, n - kmax, -1))
    return ac / ac[0]


def xcorr(a, b, kmax):
    a = a.astype(float) - a.mean(); b = b.astype(float) - b.mean()
    n = len(a)
    fa, fb = np.fft.rfft(a, 2 * n), np.fft.rfft(b, 2 * n)
    c = np.fft.irfft(fa * np.conj(fb))      # c[k] = sum a[t+k] b[t]
    lags = np.arange(-kmax, kmax + 1)
    v = np.array([c[k] if k >= 0 else c[2 * n + k] for k in lags]) / (n - np.abs(lags))
    return lags, v / (a.std() * b.std())


def runs(x, dt):
    d = np.flatnonzero(np.diff(x.astype(np.int8)))
    lens = np.diff(d) * dt
    st = x[d[:-1] + 1]
    return lens[st == 1], lens[st == 0]


def analyze(D, fig=None):
    """Считает всё по папке прогона D, рисует графики в fig (по умолчанию D/fig), пишет D/results.json."""
    fig = fig or os.path.join(D, "fig")
    os.makedirs(fig, exist_ok=True)
    plt.close("all")
    R = {}
    meta = L(D, "meta") or {}
    used = {"A": meta.get("bit_A", "A") is not None, "B": meta.get("bit_B", "B") is not None}
    # канал, который на всей шкале ЦАП ни разу не переключился (залип в 0 или 1), дальше не анализируем
    R["stuck"] = {}
    coarse = L(D, "sweep_coarse") or []
    for lab, nk in (("A", "n1"), ("B", "n2")):
        if used[lab] and coarse:
            P = np.array([r[nk] / r["N"] for r in coarse])
            if P.max() - P.min() < 0.1:
                R["stuck"][lab] = dict(state=int(round(P.mean())), P_min=float(P.min()), P_max=float(P.max()))
                used[lab] = False
                print(f"  канал {lab}: бит не переключается на всей шкале ЦАП (P≈{P.mean():.2f}), пропускаю его в анализе")
    R["used"] = used
    both = used["A"] and used["B"]

    # ---------- автокорреляция и времена пребывания у V0 ----------
    caps = L(D, "captures") or []
    tau = {}
    figA, axA = plt.subplots(1, 2, figsize=(11, 4))
    figD, axD = plt.subplots(1, 2, figsize=(11, 4))
    capres = []; dwell = {}
    for c in caps:
        dt = c["cyc"] / c["N"] / F_CPU
        A = np.load(os.path.join(D, c["name"] + "_a.npy")); B = np.load(os.path.join(D, c["name"] + "_b.npy"))
        e = {"name": c["name"], "dt_us": dt * 1e6, "T_ms": c["cyc"] / F_CPU * 1e3, "late": c["late"]}
        for lab, x, ek in [("A", A, "e1"), ("B", B, "e2")]:
            p = x.mean(); fl = np.count_nonzero(np.diff(x))
            kmax = min(len(x) // 20, 4000)
            ac = autocorr(x, kmax)
            k1 = np.argmax(ac < np.exp(-1)) if np.any(ac < np.exp(-1)) else kmax
            # подгонка exp по участку C > 0.05
            m = ac > 0.05; m[0] = False; kk = np.arange(kmax)[m][:300]
            te = np.nan
            if len(kk) > 3:
                sl = np.polyfit(kk * dt, np.log(ac[kk]), 1)[0]; te = -1 / sl
            # интегральное время: до первого перехода через 0
            z = np.argmax(ac <= 0) if np.any(ac <= 0) else kmax
            tint = dt * (0.5 + ac[1:z].sum())
            t1, t0 = runs(x, dt)
            e[lab] = dict(p1=float(p), flips=int(fl), pcnt=int(c[ek]), flips_per_s=fl / (len(x) * dt),
                          pcnt_per_s=c[ek] / (c["cyc"] / F_CPU), tau_1e_us=k1 * dt * 1e6, tau_exp_us=te * 1e6,
                          tau_int_us=tint * 1e6, mean_t1_us=float(t1.mean() * 1e6) if len(t1) else None,
                          mean_t0_us=float(t0.mean() * 1e6) if len(t0) else None,
                          cv_t1=float(t1.std() / t1.mean()) if len(t1) > 2 else None,
                          cv_t0=float(t0.std() / t0.mean()) if len(t0) > 2 else None, n_runs=int(len(t1) + len(t0)))
            if c["name"].endswith("_r0") and c["name"].startswith("cap_dt"):
                axA[0 if lab == "A" else 1].plot(np.arange(kmax) * dt * 1e6, ac, label=f"Δt={dt*1e6:.2f} мкс")
            if c["name"].startswith("cap_dt0_"):
                dwell.setdefault(lab, {"1": [], "0": []}); dwell[lab]["1"].append(t1); dwell[lab]["0"].append(t0)
        # взаимная корреляция
        lags, xc = xcorr(A, B, 200)
        n = len(A)
        e["xcorr0"] = float(xc[200]); e["xcorr_maxabs"] = float(np.max(np.abs(xc)))
        e["xcorr_lag_at_max_us"] = float(lags[np.argmax(np.abs(xc))] * dt * 1e6)
        ta = e["A"]["tau_int_us"]; tb = e["B"]["tau_int_us"]
        neff = n * dt * 1e6 / (2 * max(ta, tb, dt * 1e6))
        e["xcorr_sigma"] = float(1 / np.sqrt(max(neff, 1)))
        e["xc_lags_us"] = (lags * dt * 1e6).tolist(); e["xc"] = xc.tolist()
        capres.append(e)
    R["dwell"] = {}
    for lab in dwell:
        axd = axD[0 if lab == "A" else 1]
        for nm, ls in [("1", "-"), ("0", "--")]:
            t = np.concatenate(dwell[lab][nm]) * 1e6
            ts = np.sort(t); sf = 1 - np.arange(len(ts)) / len(ts)
            axd.semilogy(ts, sf, ls, color=COL[lab], label=f"состояние {nm}: ⟨t⟩={t.mean():.1f} мкс, CV={t.std()/t.mean():.2f}")
            axd.semilogy(ts, np.exp(-ts / t.mean()), ":", color="gray")
            R["dwell"][f"{lab}{nm}"] = dict(mean_us=float(t.mean()), median_us=float(np.median(t)), cv=float(t.std() / t.mean()),
                                         frac_lt_1us=float(np.mean(t < 1)), frac_lt_2us=float(np.mean(t < 2)), n=int(len(t)))
        axd.set_xlim(0, 150); axd.set_ylim(1e-4, 1.1)
    for i, lab in enumerate("AB"):
        axA[i].set_xscale("log"); axA[i].set_xlabel("задержка, мкс"); axA[i].set_ylabel("C(t)")
        axA[i].set_title(f"Автокорреляция бита {lab} у V₀"); axA[i].axhline(np.exp(-1), color="gray", ls=":")
        axA[i].legend(); axA[i].grid(alpha=.3)
        axD[i].set_xlabel("длительность t, мкс"); axD[i].set_ylabel("доля интервалов длиннее t")
        axD[i].set_title(f"Времена пребывания, бит {lab} (Δt=0.15 мкс); пунктир: экспонента"); axD[i].legend(fontsize=8); axD[i].grid(alpha=.3)
    figA.tight_layout(); figA.savefig(os.path.join(fig, "autocorr.png"), dpi=130)
    figD.tight_layout(); figD.savefig(os.path.join(fig, "dwell.png"), dpi=130)
    R["captures"] = [{k: v for k, v in e.items() if k not in ("xc", "xc_lags_us")} for e in capres]
    tauA = np.median([e["A"]["tau_int_us"] for e in capres if e["name"].startswith("cap_dt1000")] or [10])
    tauB = np.median([e["B"]["tau_int_us"] for e in capres if e["name"].startswith("cap_dt1000")] or [10])
    R["tau_int_us"] = {"A": float(tauA), "B": float(tauB)}

    # график взаимной корреляции
    f, ax = plt.subplots(figsize=(7, 4))
    for e in capres:
        if e["name"].endswith("_r0") and e["name"].startswith("cap_dt"):
            ax.plot(e["xc_lags_us"], e["xc"], label=f"Δt={e['dt_us']:.2f} мкс, ±σ={e['xcorr_sigma']:.3f}")
    ax.axhline(0, color="k", lw=.5); ax.set_xlabel("сдвиг B относительно A, мкс"); ax.set_ylabel("corr(A(t+k), B(t))")
    ax.set_title("Взаимная корреляция двух битов у V₀"); ax.legend(fontsize=8); ax.grid(alpha=.3)
    f.tight_layout(); f.savefig(os.path.join(fig, "xcorr.png"), dpi=130)

    # ---------- сигмоиды ----------
    fine = L(D, "sweep_fine")
    cal = L(D, "dac_cal")
    conv = {}
    if cal:   # код -> мВ на выводе ЦАП, измерено АЦП2 того же вывода под нагрузкой входа p-бита
        for lab in "AB":
            cs = np.array(sorted({r["a"] for r in cal}))
            mv = np.array([np.mean([r[f"mv{lab}_x100"] / 100 for r in cal if r["a"] == c_]) for c_ in cs])
            conv[lab] = (lambda cs, mv: (lambda x: np.interp(x, cs, mv)))(cs, mv)
            R.setdefault("dac", {})[lab] = dict(mean_step_mV=float(np.mean(np.diff(mv))), dnl_std_mV=float(np.std(np.diff(mv))),
                                                dnl_min_mV=float(np.min(np.diff(mv))), dnl_max_mV=float(np.max(np.diff(mv))))
    else:
        for lab in "AB":
            conv[lab] = lambda x: x * MV_PER_CODE
    R["mv_per_code"] = float(np.mean([R["dac"][l]["mean_step_mV"] for l in "AB"])) if cal else MV_PER_CODE
    if fine:
        f, ax = plt.subplots(1, 2, figsize=(12, 4.5))
        R["sigmoid"] = {}
        resid = {"code": {}, "mV": {}}
        for lab, nk, ck, tau_us in [("A", "n1", "a", tauA), ("B", "n2", "b", tauB)]:
            if not used[lab]:
                continue
            fits = {}
            allc, allx, allp = [], [], []
            for key, rows in fine.items():
                c = np.array([r[ck] for r in rows], float); N = np.array([r["N"] for r in rows], float)
                x = conv[lab](c)
                p = np.array([r[nk] for r in rows]) / N
                dt_us = rows[0]["cyc"] / rows[0]["N"] / F_CPU * 1e6
                fits[key] = fit_sig(x, p, N, 1 + 2 * tau_us / dt_us)
                allc.append(c); allx.append(x); allp.append(p)
                ax[0].plot(x, p, ".", ms=3, color=COL[lab], alpha=.4 if "down" in key else .8)
            c = np.concatenate(allc); x = np.concatenate(allx); p = np.concatenate(allp)
            Ntot = fine["up0"][0]["N"]
            fall = fit_sig(x, p, np.full_like(x, Ntot), 1 + 2 * tau_us / 1.0)
            xx = np.linspace(x.min(), x.max(), 400)
            ax[0].plot(xx, tanh_p(xx, fall["tanh"]["c0"], fall["tanh"]["w"]), color=COL[lab], lw=1, label=f"бит {lab}: tanh")
            ax[0].plot(xx, erf_p(xx, fall["erf"]["c0"], fall["erf"]["w"]), "--", color=COL[lab], lw=1, label=f"бит {lab}: erf (гаусс)")
            mm = (p > 0.05) & (p < 0.95)
            lin = {}
            for nm, sel in [("all", mm), ("P>0.5", mm & (p > 0.5)), ("P<0.5", mm & (p < 0.5))]:
                yy = np.arctanh(1 - 2 * p[sel]); (k1, b1), cv = np.polyfit(x[sel], yy, 1, cov=True)
                lin[nm] = dict(VT_mV=float(1 / k1), V0_mV=float(-b1 / k1), dVT_mV=float(np.sqrt(cv[0, 0]) / k1 ** 2), n=int(sel.sum()))
            ax[1].plot(x[mm], np.arctanh(1 - 2 * p[mm]), ".", ms=3, color=COL[lab], label=f"бит {lab}")
            xl = np.linspace(x[mm].min(), x[mm].max(), 50)
            ax[1].plot(xl, (xl - lin["all"]["V0_mV"]) / lin["all"]["VT_mV"], color=COL[lab], lw=.8)
            # остатки от прямой, по кодам: в кодах и в калиброванных мВ
            (kc, bc) = np.polyfit(c[mm], np.arctanh(1 - 2 * p[mm]), 1)
            (kx, bx) = np.polyfit(x[mm], np.arctanh(1 - 2 * p[mm]), 1)
            for u in np.unique(c[mm]):
                s_ = mm & (c == u); yv = np.mean(np.arctanh(1 - 2 * p[s_]))
                resid["code"].setdefault(lab, {})[u] = yv - (kc * u + bc)
                resid["mV"].setdefault(lab, {})[u] = yv - (kx * conv[lab](u) + bx)
            c0s = {k: v["tanh"]["c0"] for k, v in fits.items()}
            R["sigmoid"][lab] = dict(all=fall, per_sweep=fits, lin=lin,
                                     V0_mV=lin["all"]["V0_mV"], VT_mV=lin["all"]["VT_mV"],
                                     V0_mV_tanhfit=fall["tanh"]["c0"], VT_mV_tanhfit=fall["tanh"]["w"],
                                     sigma_mV_erffit=fall["erf"]["w"],
                                     V0_code=float(np.interp(lin["all"]["V0_mV"], conv[lab](np.arange(256.)), np.arange(256.))),
                                     hysteresis_mV=float(np.mean([c0s[k] for k in c0s if "up" in k]) - np.mean([c0s[k] for k in c0s if "down" in k])),
                                     sweep_spread_mV=float(np.std(list(c0s.values()))))
        for kind in ("code", "mV"):
            if len(resid[kind]) < 2:
                continue
            ra, rb = resid[kind]["A"], resid[kind]["B"]; com = sorted(set(ra) & set(rb))
            if len(com) > 4:
                R[f"resid_corr_AB_{kind}"] = float(np.corrcoef([ra[k] for k in com], [rb[k] for k in com])[0, 1])
        xlab = "напряжение на выводе ЦАП, мВ (откалибровано)" if cal else "код ЦАП × 12.9 мВ (номинал)"
        ax[0].set_xlabel(xlab); ax[0].set_ylabel("P(выход = 1)"); ax[0].legend(fontsize=8); ax[0].grid(alpha=.3)
        ax[0].set_title("Сигмоиды (4 развёртки: 2 вверх, 2 вниз)")
        ax[1].set_xlabel(xlab); ax[1].set_ylabel("atanh(1−2P)"); ax[1].grid(alpha=.3); ax[1].legend()
        ax[1].set_title("Линеаризация (0.05<P<0.95): прямая = закон tanh")
        f.tight_layout(); f.savefig(os.path.join(fig, "sigmoid.png"), dpi=130)

        # корреляция и частота переключений по смещению
        f, ax = plt.subplots(1, 2, figsize=(12, 4.5))
        rows = sum(fine.values(), [])
        c = np.array([r["a"] for r in rows]); N = np.array([r["N"] for r in rows], float)
        T = np.array([r["cyc"] for r in rows]) / F_CPU
        p1 = np.array([r["n1"] for r in rows]) / N; p2 = np.array([r["n2"] for r in rows]) / N
        p11 = np.array([r["n11"] for r in rows]) / N
        den = np.sqrt(p1 * (1 - p1) * p2 * (1 - p2))
        ok = den > 0.05
        rho = np.where(ok, (p11 - p1 * p2) / np.where(ok, den, 1), np.nan)
        neff = N * 1.0 / (1 + 2 * max(tauA, tauB))
        ax[1].plot(c[ok], rho[ok], "k.", ms=4)
        ax[1].fill_between(np.unique(c), -2 / np.sqrt(neff[0]), 2 / np.sqrt(neff[0]), color="gray", alpha=.2, label="±2σ для независимых")
        ax[1].axhline(0, color="k", lw=.5); ax[1].set_xlabel("код ЦАП (оба бита одинаково)"); ax[1].set_ylabel("ρ(A,B) одновременно")
        ax[1].set_title("Корреляция битов при одинаковом смещении"); ax[1].legend(); ax[1].grid(alpha=.3)
        for lab, ek, pp in [("A", "e1", p1), ("B", "e2", p2)]:
            e = np.array([r[ek] for r in rows]) / T
            ax[0].plot(c, e / 1e3, ".", ms=3, color=COL[lab], label=f"бит {lab} (PCNT)")
        ax[0].set_xlabel("код ЦАП"); ax[0].set_ylabel("переключений, тыс./с"); ax[0].set_title("Частота переключений от смещения")
        ax[0].legend(); ax[0].grid(alpha=.3)
        f.tight_layout(); f.savefig(os.path.join(fig, "rate_corr_vs_bias.png"), dpi=130)
        mid = ok & (np.abs(p1 - .5) < .3) & (np.abs(p2 - .5) < .3)
        if both and ok.any() and mid.any():
          R["rho_vs_bias"] = dict(mean_mid=float(np.nanmean(rho[mid])), min=float(np.nanmin(rho[ok])), max=float(np.nanmax(rho[ok])),
                                sigma_indep=float(1 / np.sqrt(neff[0])), points=int(ok.sum()))
        R["max_flip_rate_per_s"] = {lab: float(np.max(np.array([r[ek] for r in rows]) / T)) for lab, ek in [("A", "e1"), ("B", "e2")]}

    # ---------- наводки: развёртка одного бита, второй у V0 ----------
    xt = L(D, "xtalk")
    if xt and both:
        f, ax = plt.subplots(figsize=(7, 4.5))
        R["xtalk"] = {}
        for sw, ck, ok_, lab_o, nk_o in [("A_swept", "a", "n1", "B", "n2"), ("B_swept", "b", "n2", "A", "n1")]:
            rows = xt[sw]
            c = np.array([r[ck] for r in rows]); N = np.array([r["N"] for r in rows], float)
            po = np.array([r[nk_o] for r in rows]) / N
            ps = np.array([r[ok_] for r in rows]) / N
            ax.plot(c, po, "o-", ms=3, color=COL[lab_o], label=f"P(бит {lab_o}=1), развёртывается {sw[0]}")
            sig = R.get("sigmoid", {}).get(lab_o)
            lo, hi = ps > 0.99, ps < 0.01
            d = float(po[lo].mean() - po[hi].mean()) if lo.any() and hi.any() else np.nan
            eq = np.nan
            if sig:  # перевод сдвига вероятности в эквивалентный сдвиг V0 по наклону сигмоиды в 0.5
                eq = d * sig["VT_mV"] * 2 / R["mv_per_code"]  # dP/dc = -1/(2 VT) в середине
            R["xtalk"][sw] = dict(dP_other_when_swept_1_vs_0=d, eq_shift_code=float(eq), eq_shift_mV=float(eq * R["mv_per_code"]),
                                  P_other_mean=float(po.mean()), P_other_std=float(po.std()))
        ax.set_xlabel("код ЦАП развёртываемого бита"); ax.set_ylabel("P(второй бит = 1)"); ax.grid(alpha=.3); ax.legend(fontsize=8)
        ax.set_title("Статическая наводка: второй бит стоит у своего V₀")
        f.tight_layout(); f.savefig(os.path.join(fig, "xtalk.png"), dpi=130)

    # ---------- опрос против PCNT ----------
    rv = L(D, "rate_vs_dt"); gl = L(D, "pcnt_glitch")
    if rv:
        f, ax = plt.subplots(1, 2, figsize=(12, 4.5))
        dts = np.array([r["cyc"] / r["N"] / F_CPU * 1e6 for r in rv])
        for lab, fk, ek in [("A", "f1", "e1"), ("B", "f2", "e2")]:
            T = np.array([r["cyc"] for r in rv]) / F_CPU
            fs = np.array([r[fk] for r in rv]) / T; es = np.array([r[ek] for r in rv]) / T
            ax[0].semilogx(dts, fs / es, "o-", color=COL[lab], label=f"бит {lab}")
            R.setdefault("sampling", {})[lab] = [dict(dt_us=float(d), sampled_per_s=float(x), pcnt_per_s=float(y), ratio=float(x / y)) for d, x, y in zip(dts, fs, es)]
        tm = np.mean([R["tau_int_us"]["A"], R["tau_int_us"]["B"]])
        xx = np.logspace(np.log10(dts.min()), np.log10(dts.max()), 100)
        # для пуассоновского телеграфа: доля замеченных смен = вероятность нечётного числа смен за Δt / (ν Δt)
        nu = np.mean([R["sampling"][l][0]["pcnt_per_s"] for l in "AB" if used[l]]) * 1e-6
        ax[0].semilogx(xx, (1 - np.exp(-2 * nu * xx)) / (2 * nu * xx), "k:", label="модель: пуассоновские смены")
        ax[0].set_xlabel("шаг опроса Δt, мкс"); ax[0].set_ylabel("замечено опросом / насчитано PCNT"); ax[0].grid(alpha=.3); ax[0].legend()
        ax[0].set_title("Сколько переключений видит опрос")
        if gl:
            for lab, ek in [("A", "e1"), ("B", "e2")]:
                ns = np.array([g["glitch"] for g in gl]); e = np.array([g[ek] for g in gl], float)
                ax[1].semilogx(np.maximum(ns, 10), e / e[0], "o-", color=COL[lab], label=f"бит {lab}")
            ax[1].set_xlabel("фильтр PCNT: импульсы короче, нс, отбрасываются"); ax[1].set_ylabel("доля фронтов, оставшихся")
            ax[1].set_title("Дребезг / короткие импульсы (0 нс нарисован как 10)"); ax[1].grid(alpha=.3); ax[1].legend()
            R["glitch"] = [dict(ns=g["glitch"], e1_per_s=g["e1"] / g["ms"] * 1e3, e2_per_s=g["e2"] / g["ms"] * 1e3) for g in gl]
        f.tight_layout(); f.savefig(os.path.join(fig, "sampling_pcnt.png"), dpi=130)

    # ---------- дрейф ----------
    dr = L(D, "drift")
    if dr:
        f, ax = plt.subplots(figsize=(7, 4))
        R["drift"] = {}
        for lab, nk, ck in [("A", "n1", "a"), ("B", "n2", "b")]:
            if not used[lab]:
                continue
            t, c0 = [], []
            for d in dr:
                c = np.array([r[ck] for r in d["rows"]], float); p = np.array([r[nk] for r in d["rows"]]) / d["rows"][0]["N"]
                try:
                    popt, _ = curve_fit(tanh_p, c, p, p0=[c[np.argmin(abs(p - .5))], 5])
                    t.append(d["t"] / 60); c0.append(popt[0])
                except Exception:
                    pass
            t, c0 = np.array(t), np.array(c0)
            if len(c0) < 2:
                continue
            ax.plot(t, (c0 - c0[0]) * R["mv_per_code"], "o-", ms=3, color=COL[lab], label=f"бит {lab}")
            R["drift"][lab] = dict(c0_start=float(c0[0]), c0_end=float(c0[-1]), span_code=float(c0.max() - c0.min()),
                                   std_code=float(c0.std()), slope_code_per_min=float(np.polyfit(t, c0, 1)[0]), n=len(c0),
                                   minutes=float(t[-1]))
        ax.set_xlabel("время, мин"); ax.set_ylabel("сдвиг V₀, мВ (номинал)"); ax.grid(alpha=.3); ax.legend()
        ax.set_title("Дрейф порога V₀")
        f.tight_layout(); f.savefig(os.path.join(fig, "drift.png"), dpi=130)

    co = L(D, "sweep_coarse")
    if co:
        f, ax = plt.subplots(figsize=(7, 4))
        c = np.array([r["a"] for r in co])
        for lab, nk in [("A", "n1"), ("B", "n2")]:
            ax.plot(c, np.array([r[nk] for r in co]) / np.array([r["N"] for r in co]), ".-", color=COL[lab], label=f"бит {lab}")
        ax.set_xlabel("код ЦАП"); ax.set_ylabel("P(выход=1)"); ax.grid(alpha=.3); ax.legend(); ax.set_title("Вся шкала ЦАП")
        f.tight_layout(); f.savefig(os.path.join(fig, "sweep_coarse.png"), dpi=130)

    if caps and both:
        from scipy import signal
        f, ax = plt.subplots(1, 2, figsize=(12, 4.2))
        coh = {}
        for n, fs in [("cap_dt1000_r0", 1e6), ("cap_dt10000_r0", 1e5)]:
            if not os.path.exists(os.path.join(D, n + "_a.npy")):
                continue
            A = np.load(os.path.join(D, n + "_a.npy")).astype(float); B = np.load(os.path.join(D, n + "_b.npy")).astype(float)
            A -= A.mean(); B -= B.mean()
            fr, Pab = signal.csd(A, B, fs=fs, nperseg=4096); _, Pa = signal.welch(A, fs=fs, nperseg=4096); _, Pb = signal.welch(B, fs=fs, nperseg=4096)
            m = fr > 0
            ax[0].semilogx(fr[m], (Pab / np.sqrt(Pa * Pb)).real[m], ".", ms=2, label=f"запись Δt={1e6/fs:.0f} мкс")
            if fs == 1e6:
                ax[1].loglog(fr[m], Pa[m], color=COL["A"], label="бит A"); ax[1].loglog(fr[m], Pb[m], color=COL["B"], label="бит B")
                tc = R["tau_int_us"]["A" if used["A"] else "B"] * 1e-6
                ax[1].loglog(fr[m], 4 * 0.25 * tc / (1 + (2 * np.pi * fr[m] * tc) ** 2), "k:", label=f"лоренциан τ={tc*1e6:.1f} мкс")
            for lo, hi in [(0, 1e3), (1e3, 3e3), (3e3, 1e4), (1e4, 1e5)]:
                mm = (fr > lo) & (fr <= hi)
                if mm.any(): coh[f"{n}:{lo:.0f}-{hi:.0f}Hz"] = float(np.mean((Pab / np.sqrt(Pa * Pb)).real[mm]))
        ax[0].axhline(0, color="k", lw=.5); ax[0].set_xlabel("частота, Гц"); ax[0].set_ylabel("Re когерентности A–B")
        ax[0].set_title("Когерентность битов по частоте"); ax[0].legend(); ax[0].grid(alpha=.3)
        ax[1].set_xlabel("частота, Гц"); ax[1].set_ylabel("СПМ, 1/Гц"); ax[1].set_title("Спектр выхода у V₀"); ax[1].legend(); ax[1].grid(alpha=.3)
        f.tight_layout(); f.savefig(os.path.join(fig, "coherence.png"), dpi=130)
        R["coherence"] = coh
        R["triggered"] = triggered(D, fig, [c["name"] for c in caps if c["name"].startswith("cap_dt1000_")])

    json.dump(R, open(os.path.join(D, "results.json"), "w"), indent=1, default=float)
    return R


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--fig", default=None)
    a = ap.parse_args()
    R = analyze(a.dir, a.fig)
    print(json.dumps(R, indent=1, default=float)[:20000])



def triggered(D, fig, names, win_us=120):
    """Среднее одного бита вокруг фронтов другого: общий шум даёт отклонение ещё ДО фронта,
    «пинок» через питание — только ПОСЛЕ."""
    caps = {c["name"]: c for c in json.load(open(os.path.join(D, "captures.json")))}
    f, ax = plt.subplots(1, 2, figsize=(12, 4.2))
    out = {}
    for j, (trig, resp) in enumerate([("a", "b"), ("b", "a")]):
        acc = {+1: [], -1: []}; dt = None
        for n in names:
            c = caps[n]; dt = c["cyc"] / c["N"] / F_CPU
            X = np.load(os.path.join(D, n + f"_{trig}.npy")).astype(np.int8)
            Y = np.load(os.path.join(D, n + f"_{resp}.npy")).astype(float)
            Y -= Y.mean()
            L_ = int(win_us * 1e-6 / dt)
            d = np.diff(X)
            for sgn in (+1, -1):
                idx = np.flatnonzero(d == sgn) + 1
                idx = idx[(idx > L_) & (idx < len(X) - L_)]
                acc[sgn].append(np.mean([Y[i - L_:i + L_] for i in idx], axis=0) * len(idx))
                acc[sgn].append(len(idx))
        t = (np.arange(-L_, L_)) * dt * 1e6
        for sgn, ls in [(+1, "-"), (-1, "--")]:
            tot = sum(acc[sgn][1::2]); y = np.sum(acc[sgn][0::2], axis=0) / tot
            lab = f"{'фронт' if sgn > 0 else 'спад'} {trig.upper()} (n={tot})"
            ax[j].plot(t, y, ls, label=lab)
            pre = y[(t > -40) & (t < -2)].mean(); post = y[(t > 2) & (t < 40)].mean()
            out[f"{resp.upper()}|{trig.upper()}{'+' if sgn > 0 else '-'}"] = dict(pre_mean=float(pre), post_mean=float(post), at0=float(y[L_]))
        ax[j].axvline(0, color="k", lw=.5); ax[j].axhline(0, color="k", lw=.5)
        ax[j].set_xlabel(f"время относительно переключения {trig.upper()}, мкс")
        ax[j].set_ylabel(f"⟨{resp.upper()}⟩ − среднее"); ax[j].grid(alpha=.3); ax[j].legend(fontsize=8)
        ax[j].set_title(f"Бит {resp.upper()} вокруг переключений бита {trig.upper()}")
    f.tight_layout(); f.savefig(os.path.join(fig, "triggered.png"), dpi=130)
    return out


if __name__ == "__main__":
    main()
