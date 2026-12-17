"""Анализ пары, связанной резистором: зажатые сигмоиды, J, свободная пара, мгновенная модель, сводка по R.

Обозначения и формулы — в начале pbit/measure/coupling.py и в docs/plans/coupling_plan.md.
"""
import json, math, os
import numpy as np

from pbit.measure.coupling import F_CPU, KEY, other
from pbit.util import parse_ohm, fmt_ohm, load, CalMap, v0_interp, usable_cal  # noqa: F401 (реэкспорт)

# ---------------------------------------------------------------- анализ
def fit_tanh(x, p, N, neff_fac):
    """P = ½(1 − tanh((x − V0)/V_T)), взвешенный МНК. Возвращает V0, V_T, ошибки, χ²/ndf."""
    from scipy.optimize import curve_fit
    x, p = np.asarray(x, float), np.asarray(p, float)
    f = lambda v, v0, vt: 0.5 * (1 - np.tanh((v - v0) / vt))
    sig = np.sqrt(np.clip(p * (1 - p), 1 / N, None) * neff_fac / N)
    v0g = v0_interp(x, p)
    span = abs(x[np.argmin(abs(p - .2))] - x[np.argmin(abs(p - .8))]) or 50.0
    popt, pcov = curve_fit(f, x, p, p0=[v0g, span / 1.4], sigma=sig, absolute_sigma=True, maxfev=20000)
    m = (p > 0.002) & (p < 0.998)
    chi2 = float(np.sum(((p - f(x, *popt)) / sig)[m] ** 2))
    return dict(V0=float(popt[0]), VT=float(abs(popt[1])), dV0=float(np.sqrt(pcov[0, 0])),
                dVT=float(np.sqrt(pcov[1, 1])), chi2_ndf=chi2 / max(1, int(m.sum()) - 2))


def joint(n1, n2, n11, N):
    """Совместные вероятности, ρ, J_eff = ¼ ln(P11 P00 / P10 P01) и их ошибки (N — число независимых отсчётов)."""
    n10, n01 = n1 - n11, n2 - n11
    n00 = N - n1 - n2 + n11
    cnt = np.array([n00, n01, n10, n11], float)     # порядок (A,B): 00, 01, 10, 11
    P = cnt / N
    pa, pb = n1 / N, n2 / N
    cov = P[3] - pa * pb
    rho = cov / math.sqrt(max(pa * (1 - pa) * pb * (1 - pb), 1e-12))
    c = np.maximum(cnt, 0.5)
    J = 0.25 * math.log(c[3] * c[0] / (c[2] * c[1]))
    dJ = 0.25 * math.sqrt(np.sum(1 / c))
    return dict(P00=P[0], P01=P[1], P10=P[2], P11=P[3], mA=2 * pa - 1, mB=2 * pb - 1, rho=rho,
                drho=1 / math.sqrt(N), atanh_rho=math.atanh(max(-0.999, min(0.999, rho))), J_eff=J, dJ_eff=dJ, N=N)


def stationary_gibbs(pA_given_B, pB_given_A):
    """Стационарное распределение 4 состояний при случайном поочерёдном обновлении (мгновенный отклик).
    pA_given_B[s] = P(A=1 | B=s), pB_given_A[s] = P(B=1 | A=s). Возвращает P[a, b]."""
    st = [(a, bb) for a in (0, 1) for bb in (0, 1)]
    T = np.zeros((4, 4))
    for i, (a, bb) in enumerate(st):
        for upd in ("A", "B"):
            if upd == "A":
                p1 = pA_given_B[bb]
                for na, pr in ((1, p1), (0, 1 - p1)):
                    T[i, st.index((na, bb))] += 0.5 * pr
            else:
                p1 = pB_given_A[a]
                for nb, pr in ((1, p1), (0, 1 - p1)):
                    T[i, st.index((a, nb))] += 0.5 * pr
    w, v = np.linalg.eig(T.T)
    pi = np.real(v[:, np.argmin(np.abs(w - 1))])
    pi = np.clip(pi / pi.sum(), 0, None)
    pi = pi / pi.sum()
    return pi.reshape(2, 2)


def xcorr(a, b, kmax):
    a = a.astype(float) - a.mean(); b = b.astype(float) - b.mean()
    n = len(a)
    fa, fb = np.fft.rfft(a, 2 * n), np.fft.rfft(b, 2 * n)
    c = np.fft.irfft(fa * np.conj(fb))          # c[k] = Σ a[t+k]·b[t]: k>0 — A позже B
    lags = np.arange(-kmax, kmax + 1)
    v = np.array([c[k] if k >= 0 else c[2 * n + k] for k in lags]) / (n - np.abs(lags))
    return lags, v / (a.std() * b.std() + 1e-12)


def tau_int(x, dt, kmax=2000):
    x = x.astype(float) - x.mean()
    n = len(x)
    f = np.fft.rfft(x, 2 * n)
    ac = np.fft.irfft(f * np.conj(f))[:kmax] / np.arange(n, n - kmax, -1)
    ac = ac / ac[0]
    z = np.argmax(ac <= 0) if np.any(ac <= 0) else kmax
    return dt * (0.5 + ac[1:z].sum())


def theory_gain(meta):
    """Безразмерный коэффициент ΔV0 / ΔV_out для резистора связи (без знака направления).

    node="sig": выход → R_out + R_c → вход шума (+) компаратора, шум туда же через R_s:  +R_s/(R_s+R_out+R_c)
    node="th":  выход → R_out + R_c → узел порога, ЦАП туда же через R_s:            −R_s/(R_out+R_c)
    Старые прогоны без поля node считаются "th" с R_out = 0, как раньше.
    """
    Rs, Rc = meta.get("R_s"), meta.get("R_c")
    Rout = meta.get("R_out") or 0.0
    node = meta.get("node", "th")
    if Rs is None or Rc is None:
        return None
    if math.isinf(Rc):
        return 0.0
    if node == "sig":
        return Rs / (Rs + Rout + Rc)
    return -Rs / (Rout + Rc)


def joint_record(D):
    """Совместные состояния (A,B) с шагом 50 мкс: P(s_A s_B), J_eff и запаздывающие совместные вероятности."""
    jm = load(D, "joint")
    if not jm:
        return None
    A = np.load(os.path.join(D, "joint_dt50us_a.npy")).astype(np.int8)
    B = np.load(os.path.join(D, "joint_dt50us_b.npy")).astype(np.int8)
    n = len(A)
    r = joint(int(A.sum()), int(B.sum()), int((A & B).sum()), n)
    # независимы ли соседние отсчёты (иначе ошибки занижены)
    ac = lambda x: float(np.corrcoef(x[:-1], x[1:])[0, 1])
    r["autocorr_lag1_A"], r["autocorr_lag1_B"] = ac(A), ac(B)
    # кто ведёт на шаге 50 мкс: C_AB(+Δ) = corr(A(t+Δ), B(t)), C_BA(+Δ) = corr(B(t+Δ), A(t))
    cab = float(np.corrcoef(A[1:], B[:-1])[0, 1]); cba = float(np.corrcoef(B[1:], A[:-1])[0, 1])
    r["C_AB_50us"], r["C_BA_50us"], r["C_diff_50us"] = cab, cba, cab - cba
    r["dC_diff_50us"] = math.sqrt(2.0 / n)
    # cyc — 32-битный счётчик тактов: при 400 000 × 50 мкс он переполняется (4.8·10⁹ > 2³²), поэтому шаг берём из dt_ns
    r["dt_us"] = jm["dt_ns"] / 1000 if jm.get("dt_ns") else jm["cyc"] / jm["N"] / F_CPU * 1e6
    return r


def lagged_J(caps_ab, k, n_blocks=20):
    """J_eff по парам (A(t+k), B(t)) из записей с шагом 1 мкс и то же без сдвига (k = 0).

    Соседние отсчёты сильно коррелированы (τ ≈ 10 шагов), поэтому ошибку считаем по блокам: каждая запись режется
    на n_blocks кусков (по 20 мс ≫ τ), J считается в каждом, ошибка = разброс / √(число блоков). Разность
    J(k) − J(0) берётся поблочно, так что общие флуктуации сокращаются и её ошибка честная.
    """
    def J_of(a, b):
        n11 = np.count_nonzero(a & b); n1 = np.count_nonzero(a); n2 = np.count_nonzero(b)
        return joint(n1, n2, n11, len(a))["J_eff"]

    Jk, J0, tot = [], [], {"k": [0, 0, 0, 0], "0": [0, 0, 0, 0]}
    for A, B in caps_ab:
        if k >= 0:
            a, b = A[k:], B[:len(B) - k]          # A(t+k), B(t)
        else:
            a, b = A[:len(A) + k], B[-k:]         # A(t−|k|), B(t)
        L_ = len(a) // n_blocks
        for i in range(n_blocks):
            sl = slice(i * L_, (i + 1) * L_)
            Jk.append(J_of(a[sl], b[sl])); J0.append(J_of(A[sl], B[sl]))
        for key, (x, y) in (("k", (a, b)), ("0", (A, B))):
            tot[key][0] += np.count_nonzero(x); tot[key][1] += np.count_nonzero(y)
            tot[key][2] += np.count_nonzero(x & y); tot[key][3] += len(x)
    Jk, J0 = np.array(Jk), np.array(J0)
    nb = len(Jk)
    Jk_all = joint(*tot["k"])["J_eff"]; J0_all = joint(*tot["0"])["J_eff"]
    return dict(J_lag=Jk_all, dJ_lag=float(Jk.std(ddof=1) / np.sqrt(nb)),
                J_0=J0_all, dJ_0=float(J0.std(ddof=1) / np.sqrt(nb)),
                diff=Jk_all - J0_all, ddiff=float((Jk - J0).std(ddof=1) / np.sqrt(nb)), n_blocks=nb)


def dwell4(A, B, dt):
    """Среднее время пребывания в каждом из 4 совместных состояний (мкс) и их доли."""
    s = A.astype(np.int8) + 2 * B.astype(np.int8)            # 0: A0B0, 1: A1B0, 2: A0B1, 3: A1B1
    ch = np.flatnonzero(np.diff(s)) + 1
    starts = np.r_[0, ch]; ends = np.r_[ch, len(s)]
    lens = (ends - starts)[1:-1] * dt * 1e6; st = s[starts][1:-1]
    out = {}
    for k, name in enumerate(("00", "10", "01", "11")):          # имя — «A B»
        L_ = lens[st == k]
        out[name] = dict(frac=float(np.mean(s == k)), mean_us=float(L_.mean()) if len(L_) else None, n=int(len(L_)))
    return out


def analyze_pair(D, make_figs=True):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    meta, cal, clamp = load(D, "meta"), load(D, "cal"), load(D, "clamp")
    free, caps, cond, grid = load(D, "free"), load(D, "captures") or [], load(D, "cond"), load(D, "grid")
    cal, cal_src = usable_cal(cal, D)
    if cal_src.startswith("своя") and meta.get("cal_source"):
        cal_src = meta["cal_source"]               # прогон уже подставил чужую калибровку при съёме
    vd_valid = meta.get("vd_valid", cal_src.startswith("своя"))   # без C5/C5′ АЦП не видит вывод ЦАП
    cm = CalMap(cal)
    R = {"R_c": meta.get("R_c"), "R_s": meta.get("R_s"), "dir": meta.get("dir"), "cal_source": cal_src}
    neff_clamp = 1 + 2 * 10.0 / 1.0                    # τ≈10 мкс, шаг 1 мкс

    # --- зажатые сигмоиды → ΔV0, V_T, J_clamp
    R["clamp"] = {}
    for tgt in "AB":
        src = other(tgt)
        fits = {}
        for s in (0, 1):
            c = clamp[f"{tgt}|{src}={s}"]
            x = cm.mv(tgt, [r["a" if tgt == "A" else "b"] for r in c["rows"]])
            p = np.array([r[KEY(tgt)] / r["N"] for r in c["rows"]])
            fits[s] = fit_tanh(x, p, c["rows"][0]["N"], neff_clamp)
            fits[s]["src_P1"] = c["src_P1"]
            fits[s]["vd_tgt_mV"] = c["vd_tgt_mV"]
        dV0 = fits[1]["V0"] - fits[0]["V0"]
        ddV0 = math.hypot(fits[1]["dV0"], fits[0]["dV0"])
        VT = 0.5 * (fits[0]["VT"] + fits[1]["VT"])
        R["clamp"][tgt] = dict(source=src, fit_src0=fits[0], fit_src1=fits[1], dV0_mV=dV0, ddV0_mV=ddV0, VT_mV=VT,
                               V0mid_mV=0.5 * (fits[0]["V0"] + fits[1]["V0"]),
                               J=dV0 / (2 * VT), dJ=ddV0 / (2 * VT),
                               dac_pin_shift_mV=(fits[1]["vd_tgt_mV"] - fits[0]["vd_tgt_mV"]) if vd_valid else None)

    # --- теория
    vs = meta.get("vswing_mV")
    R["theory"] = {}
    for tgt in "AB":
        src = other(tgt)
        linked = meta.get("dir") in ("both", f"{src}{tgt}")
        g = theory_gain(meta) if linked else 0.0
        th = None
        if vs and g is not None:
            th = dict(gain=g, dV0_mV=vs * g, J=vs * g / (2 * R["clamp"][tgt]["VT_mV"]))
        R["theory"][tgt] = th

    # --- свободная пара
    if free:
        n1 = sum(r["n1"] for r in free); n2 = sum(r["n2"] for r in free)
        n11 = sum(r["n11"] for r in free); N = sum(r["N"] for r in free)
        R["free"] = joint(n1, n2, n11, N)
        # мгновенная модель: условные вероятности из зажатых сигмоид в рабочей точке
        mid = meta["mid_code"]
        pc = {}
        for tgt in "AB":
            v = cm.mv(tgt, [mid[tgt]])[0]
            pc[tgt] = [0.5 * (1 - math.tanh((v - R["clamp"][tgt][f"fit_src{s}"]["V0"]) / R["clamp"][tgt][f"fit_src{s}"]["VT"]))
                       for s in (0, 1)]
        Pi = stationary_gibbs(pc["A"], pc["B"])
        jn = joint(Pi[1].sum() * 1e9, Pi[:, 1].sum() * 1e9, Pi[1, 1] * 1e9, 1e9)
        R["inst_model"] = dict(J_eff=jn["J_eff"], rho=jn["rho"], mA=jn["mA"], mB=jn["mB"],
                               P_A1_given_B=pc["A"], P_B1_given_A=pc["B"])
        R["eta"] = R["free"]["J_eff"] / jn["J_eff"] if abs(jn["J_eff"]) > 0.02 else None

    # --- сырые записи: τ, взаимная корреляция по сдвигу, асимметрия «кто ведёт»
    if caps:
        xs = []
        taus = {"A": [], "B": []}
        for c in caps:
            dt = c["cyc"] / c["N"] / F_CPU
            A = np.load(os.path.join(D, c["name"] + "_a.npy")); B = np.load(os.path.join(D, c["name"] + "_b.npy"))
            taus["A"].append(tau_int(A, dt) * 1e6); taus["B"].append(tau_int(B, dt) * 1e6)
            kmax = int(round(200e-6 / dt))
            lags, xc = xcorr(A, B, kmax)
            xs.append(xc)
        xc = np.mean(xs, axis=0)
        lag_us = lags * dt * 1e6
        k = np.argmax(np.abs(xc))
        pos, neg = np.sum(np.abs(xc[lags > 0])), np.sum(np.abs(xc[lags < 0]))
        anti = xc[lags > 0] - xc[lags < 0][::-1]                 # C_AB(t) − C_BA(t), t > 0: ноль при взаимной связи
        c0 = caps[0]
        A0 = np.load(os.path.join(D, c0["name"] + "_a.npy")); B0 = np.load(os.path.join(D, c0["name"] + "_b.npy"))
        R["dwell4"] = dwell4(A0, B0, c0["cyc"] / c0["N"] / F_CPU)
        # J_eff со сдвигом на пик взаимной корреляции: насколько связь «сильнее», если смотреть с запаздыванием
        k_peak = int(lags[np.argmax(np.abs(xc))])
        pairs = [(np.load(os.path.join(D, c["name"] + "_a.npy")).astype(bool),
                  np.load(os.path.join(D, c["name"] + "_b.npy")).astype(bool)) for c in caps]
        lj = lagged_J(pairs, k_peak)
        lj["lag_us"] = float(k_peak * dt * 1e6)
        R["lagJ"] = lj
        R["xcorr"] = dict(lag_us=lag_us.tolist(), xc=xc.tolist(), rho0=float(xc[kmax]),
                          anti_lag_us=lag_us[lags > 0].tolist(), anti=anti.tolist(),
                          anti_max=float(anti[np.argmax(np.abs(anti))]), anti_lag_at_max_us=float(lag_us[lags > 0][np.argmax(np.abs(anti))]),
                          peak=float(xc[k]), peak_lag_us=float(lag_us[k]),
                          asym=float((pos - neg) / (pos + neg + 1e-12)),
                          tau_A_us=float(np.mean(taus["A"])), tau_B_us=float(np.mean(taus["B"])))

    # --- условные сигмоиды и проверка взаимности
    if cond:
        R["cond"] = {}
        for tgt in "AB":
            c = cond[tgt]; src = c["source"]
            rows = c["rows"]
            codes = [r["a" if tgt == "A" else "b"] for r in rows]
            x = cm.mv(tgt, codes)
            nT = np.array([r[KEY(tgt)] for r in rows], float)
            nS = np.array([r[KEY(src)] for r in rows], float)
            n11 = np.array([r["n11"] for r in rows], float)
            N = np.array([r["N"] for r in rows], float)
            pT_S1 = n11 / np.maximum(nS, 1)
            pT_S0 = (nT - n11) / np.maximum(N - nS, 1)
            pS = nS / N
            neff = 1 + 2 * 10.0 / (c["rows"][0]["dt_ns"] / 1000)
            out = dict(source=src, x_mV=x.tolist(), P_T1_S1=pT_S1.tolist(), P_T1_S0=pT_S0.tolist(), P_S1=pS.tolist())
            try:
                f1 = fit_tanh(x, pT_S1, float(np.median(nS)), neff)
                f0 = fit_tanh(x, pT_S0, float(np.median(N - nS)), neff)
                out.update(fit_S1=f1, fit_S0=f0, dV0_mV=f1["V0"] - f0["V0"],
                           ddV0_mV=math.hypot(f1["dV0"], f0["dV0"]))
                out["J"] = out["dV0_mV"] / (f1["VT"] + f0["VT"])
                if abs(R["clamp"][tgt]["dV0_mV"]) > 3 * R["clamp"][tgt]["ddV0_mV"]:
                    out["ratio_to_clamp"] = out["dV0_mV"] / R["clamp"][tgt]["dV0_mV"]
            except Exception as e:
                out["fit_error"] = str(e)
            # взаимность: меняется ли ⟨m_S⟩, когда двигаем порог мишени? (для односторонней связи — нет)
            sl = np.polyfit(x, 2 * pS - 1, 1)
            resid = (2 * pS - 1) - np.polyval(sl, x)
            dsl = float(np.sqrt(np.sum(resid ** 2) / max(1, len(x) - 2) / np.sum((x - x.mean()) ** 2)))
            out["dmS_dVT_per_V"] = float(sl[0] * 1000); out["ddmS_dVT_per_V"] = dsl * 1000
            out["mS_span"] = float((2 * pS - 1).max() - (2 * pS - 1).min())
            R["cond"][tgt] = out

    # --- сетка смещений: J_eff в каждой точке
    if grid:
        g = []
        for r in grid:
            j = joint(r["n1"], r["n2"], r["n11"], r["N"])
            g.append(dict(a=r["a"], b=r["b"], mA=j["mA"], mB=j["mB"], J_eff=j["J_eff"], dJ_eff=j["dJ_eff"]))
        Js = np.array([x["J_eff"] for x in g]); dJs = np.array([x["dJ_eff"] for x in g])
        w = 1 / dJs ** 2
        Jm = float(np.sum(w * Js) / np.sum(w))
        R["grid"] = dict(points=g, J_mean=Jm, chi2_ndf=float(np.sum(((Js - Jm) / dJs) ** 2) / max(1, len(Js) - 1)),
                         J_spread=float(Js.std()))

    jr = joint_record(D)
    if jr:
        R["joint"] = jr

    with open(os.path.join(D, "results.json"), "w") as f:
        json.dump(R, f, indent=1, default=float)
    if make_figs:
        figs_pair(D, R, plt)
    write_report_pair(D, meta, R)
    return R


def figs_pair(D, R, plt):
    F = os.path.join(D, "fig"); os.makedirs(F, exist_ok=True)
    clamp, cal = load(D, "clamp"), load(D, "cal")
    cm = CalMap(usable_cal(cal, D)[0])
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    for i, tgt in enumerate("BA"):
        src = other(tgt)
        for s, col in ((0, "#2563eb"), (1, "#dc2626")):
            c = clamp[f"{tgt}|{src}={s}"]
            x = cm.mv(tgt, [r["a" if tgt == "A" else "b"] for r in c["rows"]])
            p = [r[KEY(tgt)] / r["N"] for r in c["rows"]]
            ft = R["clamp"][tgt][f"fit_src{s}"]
            ax[i].plot(x, p, "o", ms=3, color=col, label=f"{src} зажат в {s}: V0={ft['V0']:.0f} мВ")
            xx = np.linspace(min(x), max(x), 200)
            ax[i].plot(xx, 0.5 * (1 - np.tanh((xx - ft["V0"]) / ft["VT"])), "-", color=col, lw=1)
        if "cond" in R and tgt in R["cond"]:
            cd = R["cond"][tgt]
            ax[i].plot(cd["x_mV"], cd["P_T1_S1"], "x", ms=3, color="#dc2626", alpha=.6, label=f"{src} свободен, условие {src}=1")
            ax[i].plot(cd["x_mV"], cd["P_T1_S0"], "x", ms=3, color="#2563eb", alpha=.6, label=f"{src} свободен, условие {src}=0")
        cl = R["clamp"][tgt]
        ax[i].set_title(f"мишень {tgt}: ΔV0 = {cl['dV0_mV']:+.1f} ± {cl['ddV0_mV']:.1f} мВ, J = {cl['J']:+.3f}")
        ax[i].set_xlabel(f"напряжение ЦАП {tgt}, мВ"); ax[i].set_ylabel(f"P({tgt}=1)"); ax[i].legend(fontsize=7)
    fig.tight_layout(); fig.savefig(os.path.join(F, "clamp_cond.png"), dpi=110); plt.close(fig)

    if "xcorr" in R:
        x = R["xcorr"]
        fig, ax = plt.subplots(figsize=(6, 4))
        ax.plot(x["lag_us"], x["xc"], color="#111827", label="C_AB(Δ) = corr(A(t+Δ), B(t))")
        if "anti" in x:
            ax.plot(x["anti_lag_us"], x["anti"], color="#dc2626", label="C_AB(t) − C_BA(t)")
            ax.legend(fontsize=7)
        ax.axvline(0, color="gray", lw=.5); ax.axhline(0, color="gray", lw=.5)
        ax.set_xlabel("сдвиг, мкс (>0: A позже B)"); ax.set_ylabel("corr(A(t+Δ), B(t))")
        ax.set_title(f"ρ(0) = {x['rho0']:+.3f}, пик {x['peak']:+.3f} при {x['peak_lag_us']:+.1f} мкс, асимметрия {x['asym']:+.2f}")
        fig.tight_layout(); fig.savefig(os.path.join(F, "xcorr.png"), dpi=110); plt.close(fig)

    # --- линеаризация зажатых сигмоид: atanh(1 − 2P) от напряжения, прямая с наклоном 1/V_T
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    for i, tgt in enumerate("BA"):
        src = other(tgt)
        for s, col in ((0, "#2563eb"), (1, "#dc2626")):
            c = clamp[f"{tgt}|{src}={s}"]
            x = cm.mv(tgt, [r["a" if tgt == "A" else "b"] for r in c["rows"]])
            p = np.array([r[KEY(tgt)] / r["N"] for r in c["rows"]])
            m = (p > 0.03) & (p < 0.97)
            ax[i].plot(x[m], np.arctanh(1 - 2 * p[m]), "o", ms=3, color=col, label=f"{src} зажат в {s}")
            ft = R["clamp"][tgt][f"fit_src{s}"]
            ax[i].plot(x[m], (x[m] - ft["V0"]) / ft["VT"], "-", color=col, lw=1)
        ax[i].axhline(0, color="gray", lw=.5)
        ax[i].set_xlabel(f"напряжение ЦАП {tgt}, мВ"); ax[i].set_ylabel("atanh(1 − 2P)")
        ax[i].set_title(f"мишень {tgt}: прямая = tanh-модель, излом = асимметрия"); ax[i].legend(fontsize=7)
    fig.tight_layout(); fig.savefig(os.path.join(F, "clamp_linear.png"), dpi=110); plt.close(fig)

    # --- совместные вероятности: измерено / мгновенная модель / независимые биты
    if "joint" in R:
        j = R["joint"]
        meas = np.array([j["P00"], j["P01"], j["P10"], j["P11"]])
        err = np.sqrt(meas * (1 - meas) / j["N"])
        pa, pb = (j["mA"] + 1) / 2, (j["mB"] + 1) / 2
        indep = np.array([(1 - pa) * (1 - pb), (1 - pa) * pb, pa * (1 - pb), pa * pb])
        # «независимые» — с теми же ⟨m_A⟩, ⟨m_B⟩, но без связи: разница столбиков и есть след J
        bars = [("измерено", meas, "#111827"), ("независимые биты с теми же ⟨m⟩", indep, "#d1d5db")]
        fig, ax = plt.subplots(figsize=(7, 4))
        w = 0.8 / len(bars); xs = np.arange(4)
        for k, (lab, v, col) in enumerate(bars):
            ax.bar(xs + (k - (len(bars) - 1) / 2) * w, v, w, color=col, label=lab,
                   yerr=err if lab == "измерено" else None, capsize=3)
        ax.set_xticks(xs); ax.set_xticklabels(["A0 B0", "A0 B1", "A1 B0", "A1 B1"])
        ax.set_ylabel("вероятность"); ax.legend(fontsize=8)
        ax.set_title(f"совместные состояния, {j['N']} пар через {j['dt_us']:.0f} мкс: J_eff = {j['J_eff']:+.3f} ± {j['dJ_eff']:.3f}")
        fig.tight_layout(); fig.savefig(os.path.join(F, "joint.png"), dpi=110); plt.close(fig)

    # --- сырые записи: кусок осциллограммы и времена пребывания в 4 совместных состояниях
    caps = load(D, "captures") or []
    if caps:
        c0 = caps[0]
        dt = c0["dt_ns"] / 1000 if c0.get("dt_ns") else c0["cyc"] / c0["N"] / F_CPU * 1e6
        A = np.load(os.path.join(D, c0["name"] + "_a.npy")); B = np.load(os.path.join(D, c0["name"] + "_b.npy"))
        n = min(len(A), int(500 / dt))
        t = np.arange(n) * dt
        fig, ax = plt.subplots(figsize=(11, 2.8))
        ax.step(t, A[:n] + 1.3, where="post", color="#2563eb", lw=.8, label="A")
        ax.step(t, B[:n], where="post", color="#dc2626", lw=.8, label="B")
        ax.set_yticks([0, 1, 1.3, 2.3]); ax.set_yticklabels(["B=0", "B=1", "A=0", "A=1"])
        ax.set_xlabel("время, мкс"); ax.set_title(f"первые 500 мкс записи {c0['name']} (шаг {dt:.2f} мкс)")
        fig.tight_layout(); fig.savefig(os.path.join(F, "traces.png"), dpi=110); plt.close(fig)

        s = A.astype(np.int8) + 2 * B.astype(np.int8)
        ch = np.flatnonzero(np.diff(s)) + 1
        starts = np.r_[0, ch]; ends = np.r_[ch, len(s)]
        lens = (ends - starts)[1:-1] * dt; st = s[starts][1:-1]
        fig, ax = plt.subplots(figsize=(6.5, 4))
        for k, (name, col) in enumerate((("A0 B0", "#2563eb"), ("A1 B0", "#16a34a"), ("A0 B1", "#f59e0b"), ("A1 B1", "#dc2626"))):
            L_ = np.sort(lens[st == k])
            if len(L_) < 3:
                continue
            ax.semilogy(L_, 1 - np.arange(len(L_)) / len(L_), color=col, label=f"{name}: ⟨t⟩ = {L_.mean():.1f} мкс, n = {len(L_)}")
        ax.set_xlabel("время пребывания, мкс"); ax.set_ylabel("доля интервалов длиннее t")
        ax.set_title("времена пребывания в совместных состояниях"); ax.legend(fontsize=7)
        fig.tight_layout(); fig.savefig(os.path.join(F, "dwell4.png"), dpi=110); plt.close(fig)

    if "grid" in R:
        g = R["grid"]["points"]
        fig, ax = plt.subplots(figsize=(6, 4))
        sc = ax.scatter([p["mA"] for p in g], [p["mB"] for p in g], c=[p["J_eff"] for p in g], cmap="coolwarm", s=80)
        plt.colorbar(sc, label="J_eff = ¼ ln(P11P00/P10P01)")
        ax.set_xlabel("⟨m_A⟩"); ax.set_ylabel("⟨m_B⟩")
        ax.set_title(f"J_eff по сетке: {R['grid']['J_mean']:+.3f}, χ²/ndf = {R['grid']['chi2_ndf']:.1f}")
        fig.tight_layout(); fig.savefig(os.path.join(F, "grid.png"), dpi=110); plt.close(fig)


def write_report_pair(D, meta, R):
    L = [f"# Связь через резистор: {os.path.basename(os.path.normpath(D))}", "",
         f"Биты A = {meta.get('bit_A')}, B = {meta.get('bit_B')}. R_c = {fmt_ohm(meta.get('R_c'))}, "
         f"R_s = {fmt_ohm(meta.get('R_s'))}, R_out = {fmt_ohm(meta.get('R_out'))}, узел {meta.get('node', 'th')}, "
         f"направление {meta.get('dir')}, размах выхода "
         f"{meta.get('vswing_mV') or '?'} мВ. Режим {meta.get('mode')}. {meta.get('note', '')}", "",
         f"Калибровка ЦАП: {R.get('cal_source', 'своя (vd)')}.", "",
         "| мишень ← источник | ΔV0 зажатый, мВ | V_T, мВ | J зажатый | J теория | ΔV0 условный, мВ | условный / зажатый | сдвиг вывода ЦАП, мВ |",
         "|---|---|---|---|---|---|---|---|"]
    for tgt in "BA":
        c = R["clamp"][tgt]; th = R["theory"].get(tgt); cd = (R.get("cond") or {}).get(tgt, {})
        L.append(f"| {tgt} ← {c['source']} | {c['dV0_mV']:+.1f} ± {c['ddV0_mV']:.1f} | {c['VT_mV']:.1f} | "
                 f"{c['J']:+.3f} ± {c['dJ']:.3f} | {('%+.3f' % th['J']) if th else '—'} | "
                 f"{('%+.1f' % cd['dV0_mV']) if 'dV0_mV' in cd else '—'} | "
                 f"{('%.2f' % cd['ratio_to_clamp']) if 'ratio_to_clamp' in cd else '—'} | {('%+.1f' % c['dac_pin_shift_mV']) if c.get('dac_pin_shift_mV') is not None else '—'} |")
    if "free" in R:
        f, im = R["free"], R["inst_model"]
        if max(abs(f["mA"]), abs(f["mB"])) > 0.6:
            L += ["", f"**ВНИМАНИЕ: рабочая точка не у h≈0 (⟨m_A⟩ = {f['mA']:+.3f}, ⟨m_B⟩ = {f['mB']:+.3f}). "
                  "J_eff = ¼ ln(P11·P00/P10·P01) от смещения не зависит, но ошибка растёт; если |⟨m⟩| > 0.95, величины ниже недостоверны.**"]
        L += ["", "Свободная пара у h≈0 (Δt = 50 мкс):", "",
              f"- ⟨m_A⟩ = {f['mA']:+.3f}, ⟨m_B⟩ = {f['mB']:+.3f}, ρ = {f['rho']:+.4f} ± {f['drho']:.4f}, "
              f"artanh ρ = {f['atanh_rho']:+.4f}",
              f"- **J_eff = ¼ ln(P11·P00/P10·P01) = {f['J_eff']:+.4f} ± {f['dJ_eff']:.4f}**",
              f"- мгновенная модель из зажатых сигмоид: J = {im['J_eff']:+.4f}, ρ = {im['rho']:+.4f}"
              + (f"; η = J_eff / J_мгн = {R['eta']:.2f}" if R.get("eta") is not None else "")]
    if "xcorr" in R:
        x = R["xcorr"]
        L += [f"- τ_A = {x['tau_A_us']:.1f} мкс, τ_B = {x['tau_B_us']:.1f} мкс; пик взаимной корреляции {x['peak']:+.3f} "
              f"при сдвиге {x['peak_lag_us']:+.1f} мкс (<0: B отстаёт от A, то есть A ведёт), асимметрия {x['asym']:+.2f}"]
    if "xcorr" in R:
        x = R["xcorr"]
        L += [f"- C_AB(t) − C_BA(t) (ноль при взаимной связи): максимум {x['anti_max']:+.3f} при t = {x['anti_lag_at_max_us']:.1f} мкс "
              "(>0: A(t+Δ) сильнее связан с B(t), то есть B ведёт; <0: ведёт A)"]
    if "lagJ" in R:
        l = R["lagJ"]
        L += [f"- **J_eff со сдвигом {l['lag_us']:+.1f} мкс** (пары A(t+Δ), B(t), записи с шагом 1 мкс): "
              f"{l['J_lag']:+.4f} ± {l['dJ_lag']:.4f}; без сдвига по тем же записям {l['J_0']:+.4f} ± {l['dJ_0']:.4f}; "
              f"выигрыш от сдвига {l['diff']:+.4f} ± {l['ddiff']:.4f} (ошибки по {l['n_blocks']} блокам)"]
    if "dwell4" in R:
        d = R["dwell4"]
        L += ["- совместные состояния (A B), доля времени / среднее время пребывания: " + ", ".join(
            f"{k}: {v['frac']:.3f} / {v['mean_us']:.1f} мкс" if v["mean_us"] else f"{k}: {v['frac']:.3f}" for k, v in d.items())]
    if "joint" in R:
        j = R["joint"]
        L += ["", f"Запись совместных состояний: {j['N']} пар (A,B) с шагом {j['dt_us']:.0f} мкс (файлы joint_dt50us_a/b.npy):", "",
              f"- P(00) = {j['P00']:.4f}, P(01) = {j['P01']:.4f}, P(10) = {j['P10']:.4f}, P(11) = {j['P11']:.4f} "
              f"(первая цифра A, вторая B; ошибка каждой ≈ {0.5 / j['N'] ** 0.5:.4f})",
              f"- J_eff = {j['J_eff']:+.4f} ± {j['dJ_eff']:.4f}, ρ = {j['rho']:+.4f}",
              f"- C_AB(50 мкс) − C_BA(50 мкс) = {j['C_diff_50us']:+.4f} ± {j['dC_diff_50us']:.4f}",
              f"- автокорреляция соседних отсчётов: A {j['autocorr_lag1_A']:+.3f}, B {j['autocorr_lag1_B']:+.3f} "
              "(близко к 0 — отсчёты независимы и ошибки честные)"]
    if "cond" in R:
        L += ["", "Взаимность: наклон ⟨m_источника⟩ по напряжению мишени (у односторонней связи ≈ 0):", ""]
        for tgt in "BA":
            cd = R["cond"][tgt]
            L.append(f"- двигаем {tgt}: d⟨m_{cd['source']}⟩/dV = {cd['dmS_dVT_per_V']:+.3f} ± {cd['ddmS_dVT_per_V']:.3f} 1/В")
    if "grid" in R:
        L += ["", f"Сетка 5×5: средний J_eff = {R['grid']['J_mean']:+.4f}, разброс {R['grid']['J_spread']:.4f}, "
                  f"χ²/ndf = {R['grid']['chi2_ndf']:.2f} (≈1, если J не зависит от смещений)"]
    L += ["", "## Графики", ""] + [f"![{f}](fig/{f}.png)" for f in
          ("clamp_cond", "clamp_linear", "joint", "xcorr", "traces", "dwell4", "grid")
          if os.path.exists(os.path.join(D, "fig", f + ".png"))]
    open(os.path.join(D, "report.md"), "w").write("\n".join(L) + "\n")


# ---------------------------------------------------------------- сводка по многим R
SUMMARY_FIELDS = ["run", "date", "bit_A", "bit_B", "R_c", "R_s", "R_out", "node", "dir", "vswing_mV",
                  "dV0_B_mV", "J_clamp_BA", "J_theory_BA", "dV0_A_mV", "J_clamp_AB", "J_theory_AB",
                  "J_eff", "dJ_eff", "rho", "atanh_rho", "J_inst", "eta", "xc_peak_lag_us", "xc_asym",
                  "P00", "P01", "P10", "P11", "J_joint", "C_diff_50us",
                  "J_eff_lag", "dJ_eff_lag", "J_eff_0cap", "J_lag_gain", "dJ_lag_gain",
                  "J_grid", "grid_chi2", "note", "path"]


def summary_row(D, root):
    meta, R = load(D, "meta"), load(D, "results")
    f = R.get("free", {})
    th = R.get("theory", {})
    return {
        "run": os.path.basename(os.path.normpath(D)), "date": meta.get("date", ""),
        "bit_A": meta.get("bit_A"), "bit_B": meta.get("bit_B"), "R_c": fmt_ohm(meta.get("R_c")),
        "R_s": fmt_ohm(meta.get("R_s")), "R_out": fmt_ohm(meta.get("R_out")), "node": meta.get("node", "th"),
        "dir": meta.get("dir"), "vswing_mV": meta.get("vswing_mV") or "",
        "dV0_B_mV": f"{R['clamp']['B']['dV0_mV']:+.1f}", "J_clamp_BA": f"{R['clamp']['B']['J']:+.3f}",
        "J_theory_BA": f"{th['B']['J']:+.3f}" if th.get("B") else "",
        "dV0_A_mV": f"{R['clamp']['A']['dV0_mV']:+.1f}", "J_clamp_AB": f"{R['clamp']['A']['J']:+.3f}",
        "J_theory_AB": f"{th['A']['J']:+.3f}" if th.get("A") else "",
        "J_eff": f"{f['J_eff']:+.4f}" if f else "", "dJ_eff": f"{f['dJ_eff']:.4f}" if f else "",
        "rho": f"{f['rho']:+.4f}" if f else "", "atanh_rho": f"{f['atanh_rho']:+.4f}" if f else "",
        "J_inst": f"{R['inst_model']['J_eff']:+.4f}" if "inst_model" in R else "",
        "eta": f"{R['eta']:.2f}" if R.get("eta") is not None else "",
        "xc_peak_lag_us": f"{R['xcorr']['peak_lag_us']:+.1f}" if "xcorr" in R else "",
        "xc_asym": f"{R['xcorr']['asym']:+.2f}" if "xcorr" in R else "",
        **({f"P{k}": f"{R['joint'][f'P{k}']:.4f}" for k in ("00", "01", "10", "11")} if "joint" in R else {}),
        "J_joint": f"{R['joint']['J_eff']:+.4f}" if "joint" in R else "",
        "C_diff_50us": f"{R['joint']['C_diff_50us']:+.4f}" if "joint" in R else "",
        "J_eff_lag": f"{R['lagJ']['J_lag']:+.4f}" if "lagJ" in R else "",
        "dJ_eff_lag": f"{R['lagJ']['dJ_lag']:.4f}" if "lagJ" in R else "",
        "J_eff_0cap": f"{R['lagJ']['J_0']:+.4f}" if "lagJ" in R else "",
        "J_lag_gain": f"{R['lagJ']['diff']:+.4f}" if "lagJ" in R else "",
        "dJ_lag_gain": f"{R['lagJ']['ddiff']:.4f}" if "lagJ" in R else "",
        "J_grid": f"{R['grid']['J_mean']:+.4f}" if "grid" in R else "",
        "grid_chi2": f"{R['grid']['chi2_ndf']:.2f}" if "grid" in R else "",
        "note": meta.get("note", ""), "path": os.path.relpath(D, root),
    }


def summarize_runs(dirs, out_png, out_md):
    """J от R по нескольким прогонам: подгонка ΔV0 = a·g + c, g = theory_gain (a — эффективный размах выхода, c — фон)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    pts = []
    for D in dirs:
        meta, R = load(D, "meta"), load(D, "results")
        if not (meta and R):
            continue
        Rc = meta.get("R_c")
        g = theory_gain(meta)
        pts.append(dict(D=D, Rc=Rc, g=0.0 if g is None else g, meta=meta, R=R))
    if not pts:
        return None
    pts.sort(key=lambda p: p["g"])
    res = {}
    fig, ax = plt.subplots(1, 2, figsize=(12, 4.5))
    for tgt, col in (("B", "#dc2626"), ("A", "#2563eb")):
        g = np.array([p["g"] for p in pts])                       # теоретический ΔV0/ΔV_out (см. theory_gain)
        dv = np.array([p["R"]["clamp"][tgt]["dV0_mV"] for p in pts])
        ddv = np.array([max(p["R"]["clamp"][tgt]["ddV0_mV"], 0.3) for p in pts])
        J = np.array([p["R"]["clamp"][tgt]["J"] for p in pts])
        ax[0].errorbar(g, dv, ddv, fmt="o", color=col, label=f"мишень {tgt}")
        if len(set(g)) >= 2:
            w = 1 / ddv ** 2
            A = np.vstack([g, np.ones_like(g)]).T
            cov = np.linalg.inv(A.T @ (A * w[:, None]))
            k, c0 = cov @ (A.T @ (w * dv))
            gg = np.linspace(0, g.max() * 1.05, 50)
            ax[0].plot(gg, k * gg + c0, "-", color=col, lw=1)
            # наклон = эффективный размах выхода, мВ; сравнить с измеренным мультиметром vswing
            vs = pts[0]["meta"].get("vswing_mV")
            res[tgt] = dict(slope_mV=float(k), dslope=float(np.sqrt(cov[0, 0])), offset_mV=float(c0),
                            doffset=float(np.sqrt(cov[1, 1])), ratio_to_vswing=float(k / vs) if vs else None)
        ax[1].plot(g, J, "o", color=col, label=f"J зажатый, мишень {tgt}")
    Je = np.array([p["R"].get("free", {}).get("J_eff", np.nan) for p in pts])
    dJe = np.array([p["R"].get("free", {}).get("dJ_eff", np.nan) for p in pts])
    Ji = np.array([p["R"].get("inst_model", {}).get("J_eff", np.nan) for p in pts])
    gk = np.array([p["g"] for p in pts])
    ax[1].errorbar(gk, Je, dJe, fmt="s", color="#111827", label="J_eff свободной пары")
    ax[1].plot(gk, Ji, "^", mfc="none", color="#6b7280", label="мгновенная модель")
    ax[0].set_xlabel("теоретический коэффициент ΔV0/ΔV_out"); ax[0].set_ylabel("ΔV0 зажатый, мВ"); ax[0].legend(); ax[0].axhline(0, color="gray", lw=.5)
    ax[1].set_xlabel("теоретический коэффициент ΔV0/ΔV_out"); ax[1].set_ylabel("J"); ax[1].legend(fontsize=8); ax[1].axhline(0, color="gray", lw=.5)
    fig.tight_layout(); fig.savefig(out_png, dpi=110); plt.close(fig)

    L = ["# Связь через резистор: сводка по R", "",
         "| R_c | J зажатый B←A | J теория B←A | J зажатый A←B | J_eff свободной пары | J мгновенная модель | η | пик xcorr, мкс |",
         "|---|---|---|---|---|---|---|---|"]
    for p in pts:
        R = p["R"]; th = R.get("theory", {})
        L.append(f"| {fmt_ohm(p['Rc'])} | {R['clamp']['B']['J']:+.3f} | {('%+.3f' % th['B']['J']) if th.get('B') else '—'} | "
                 f"{R['clamp']['A']['J']:+.3f} | "
                 f"{('%+.4f ± %.4f' % (R['free']['J_eff'], R['free']['dJ_eff'])) if 'free' in R else '—'} | "
                 f"{('%+.4f' % R['inst_model']['J_eff']) if 'inst_model' in R else '—'} | "
                 f"{('%.2f' % R['eta']) if R.get('eta') is not None else '—'} | "
                 f"{('%+.1f' % R['xcorr']['peak_lag_us']) if 'xcorr' in R else '—'} |")
    L.append("")
    for tgt, r in res.items():
        L.append(f"- мишень {tgt}: ΔV0 = ({r['slope_mV']:+.0f} ± {r['dslope']:.0f}) мВ · g {r['offset_mV']:+.1f} ± {r['doffset']:.1f} мВ"
                 + (f"; эффективный размах / измеренный = {r['ratio_to_vswing']:.3f}" if r.get("ratio_to_vswing") else ""))
    L += ["", f"![](" + os.path.basename(out_png) + ")"]
    open(out_md, "w").write("\n".join(L) + "\n")
    return res




def format_pair_summary(R):
    """Короткая сводка прогона для терминала: по строке на величину, без широких таблиц."""
    L = [f"Калибровка ЦАП: {R.get('cal_source', 'своя (vd)')}", "",
         "Зажатые сигмоиды (источник стоит в 1, потом в 0):"]
    for tgt in "BA":
        c = R["clamp"][tgt]; th = (R.get("theory") or {}).get(tgt)
        L.append(f"  {tgt} ← {c['source']}:  ΔV0 = {c['dV0_mV']:+7.1f} ± {c['ddV0_mV']:.1f} мВ   V_T = {c['VT_mV']:5.1f} мВ")
        L.append(f"           J = {c['J']:+.3f} ± {c['dJ']:.3f}   теория {('%+.3f' % th['J']) if th else '—'}")
    f = R.get("free")
    if f:
        L += ["", f"Свободная пара: ⟨m_A⟩ = {f['mA']:+.3f}, ⟨m_B⟩ = {f['mB']:+.3f}"]
        if max(abs(f["mA"]), abs(f["mB"])) > 0.6:
            L.append("  ВНИМАНИЕ: рабочая точка не у h≈0" + (" — величины ниже недостоверны, перемерить"
                     if max(abs(f["mA"]), abs(f["mB"])) > 0.95 else ": J_eff верен, но ошибка больше"))
        L.append(f"  J_eff  = {f['J_eff']:+.4f} ± {f['dJ_eff']:.4f}")
        if "inst_model" in R:
            eta = R.get("eta")
            L.append(f"  J_inst = {R['inst_model']['J_eff']:+.4f}   η = J_eff/J_inst = {('%.2f' % eta) if eta is not None else '—'}")
    if "joint" in R:
        j = R["joint"]
        L.append(f"  по {j['N']} совместным отсчётам: J_eff = {j['J_eff']:+.4f} ± {j['dJ_eff']:.4f}")
    if "xcorr" in R:
        L.append(f"  пик взаимной корреляции при сдвиге {R['xcorr']['peak_lag_us']:+.1f} мкс")
    if "lagJ" in R:
        g = R["lagJ"]
        L.append(f"  J со сдвигом = {g['J_lag']:+.4f} ± {g['dJ_lag']:.4f}, без сдвига {g['J_0']:+.4f}, "
                 f"выигрыш {g['diff']:+.4f} ± {g['ddiff']:.4f}")
    if "grid" in R:
        L.append(f"  сетка 5×5: J = {R['grid']['J_mean']:+.4f}, χ²/ndf = {R['grid']['chi2_ndf']:.2f}")
    return "\n".join(L)
