#!/usr/bin/env python3
"""Два p-бита, связанные резистором: съём, анализ, сводка по нескольким R.

Запуск через src/pbit.py (команды couple, couple-analyze, couple-summary). План и схема: docs/coupling_plan.md.

Обозначения
  x ∈ {0,1}  состояние выхода, m = 2x − 1 ∈ {−1,+1}  изинговый спин.
  Выход бита инвертирует: выше напряжение порога → реже 1. Поэтому для бита T
      P(T=1 | S=s) = ½·(1 − tanh((V − V0(s)) / V_T)),
      V0(s) = V0mid + ΔV0·m_s/2   →   h_T = (V0mid − V)/V_T,   J_TS = ΔV0 / (2·V_T).
  ΔV0 = V0(S=1) − V0(S=0) — сдвиг сигмоиды T, когда выход источника S стоит в 1 против 0.
  Все напряжения в мВ на выводе ЦАП (калибровка встроенным АЦП, как в bench_measure).

Теория для схемы «выход S → R_c → узел порога T, ЦАП → R_s → тот же узел»:
      ΔV0_theory = −ΔV_out · R_s' / R_c ,     R_s' = R_s + R_dac (выходное сопротивление ЦАП)
      J_theory   = ΔV0_theory / (2·V_T)        (V_T в тех же единицах ЦАП, при этом же R_c)
  Знак минус: высокий выход S поднимает порог T и делает T=1 реже, то есть связь антиферромагнитная.

Свободная пара (оба бита переключаются сами) у точки h = 0:
      J_eff = ¼·ln(P11·P00 / (P10·P01))   (лог-отношение шансов, верно при любых ⟨m⟩)
      ρ = corr(x_A, x_B),  при ⟨m⟩ = 0  ρ = tanh(J_eff)
  Мгновенная модель (бит отвечает на вход соседа сразу) предсказывает J_eff из «зажатых» сигмоид.
  Отношение η = J_eff / J_inst показывает, сколько статического веса доживает до динамики.
"""
import json, math, os, re, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
F_CPU = 240e6
PIN_HI_CODE, PIN_LO_CODE = 0, 255     # код ЦАП, которым «зажимаем» выход источника: 0 → выход 1, 255 → выход 0


# ---------------------------------------------------------------- утилиты
def parse_ohm(s):
    """'100k' → 1e5, '1M' → 1e6, '4.7k' → 4700, 'inf'/'open'/'-' → inf."""
    if s is None:
        return None
    s = str(s).strip().lower().replace("ом", "").replace("ohm", "").replace(",", ".")
    if s in ("inf", "open", "-", "none", "∞"):
        return math.inf
    m = re.fullmatch(r"([0-9.]+)\s*([kкmм]?)", s)
    if not m:
        raise ValueError(f"не понимаю сопротивление {s!r}; примеры: 100k, 1M, 47000, inf")
    mult = {"": 1, "k": 1e3, "к": 1e3, "m": 1e6, "м": 1e6}[m.group(2)]
    return float(m.group(1)) * mult


def fmt_ohm(r):
    if r is None:
        return "?"
    if math.isinf(r):
        return "inf"
    if r >= 1e6:
        return f"{r / 1e6:g}M"
    if r >= 1e3:
        return f"{r / 1e3:g}k"
    return f"{r:g}"


def save(D, name, obj):
    with open(os.path.join(D, name + ".json"), "w") as f:
        json.dump(obj, f, indent=1)


def load(D, name):
    p = os.path.join(D, name + ".json")
    return json.load(open(p)) if os.path.exists(p) else None


def KEY(lab):            # поля ответа MEAS: n1 — канал A, n2 — канал B
    return "n1" if lab == "A" else "n2"


def other(lab):
    return "B" if lab == "A" else "A"


def set_codes(b, lab, code, other_code):
    if lab == "A":
        b.set(code, other_code)
    else:
        b.set(other_code, code)


# ---------------------------------------------------------------- съём
PLANS = {
    "quick": dict(cal_n=300, clamp_N=30000, free_reps=1, free_N=100000, caps=1, cond_N=20000, cond_dt=10000, grid=False),
    "full": dict(cal_n=1000, clamp_N=50000, free_reps=3, free_N=200000, caps=2, cond_N=50000, cond_dt=10000, grid=True),
}


def measure_pair(b, D, mode, meta, log=print):
    """Весь цикл съёма для одного значения R. meta: bit_A, bit_B, R_c, R_s, dir, vswing_mV, note."""
    P = dict(PLANS[mode])
    if meta.get("grid") is not None:
        P["grid"] = meta["grid"]
    os.makedirs(D, exist_ok=True)
    meta = dict(meta, mode=mode, t_start=time.time(), date=time.strftime("%Y-%m-%d %H:%M"), fw="fromesp/bench v1",
                kind="coupling")
    save(D, "meta", meta)

    log("1/6 калибровка ЦАП через АЦП (0…255)")
    cal = []
    for c in range(0, 256):
        b.set(c, c, 0.005)
        r = b._kv(b._cmd(f"vd 1 {P['cal_n']}", "VD", timeout=30))
        cal.append(dict(code=c, mvA=r["mvA_x100"] / 100, mvB=r["mvB_x100"] / 100))
    save(D, "cal", cal)

    log("2/6 грубая развёртка (оба бита вместе)")
    coarse = []
    for c in range(0, 256, 2):
        b.set(c, c, 0.01)
        coarse.append(b.meas(20000, 2000))
    save(D, "coarse", coarse)

    log("3/6 «зажатые» сигмоиды: источник стоит в 1 или в 0, мишень развёртывается")
    clamp = {}
    for tgt in "BA":
        src = other(tgt)
        for pin_code, s_state in ((PIN_HI_CODE, 1), (PIN_LO_CODE, 0)):
            # грубо найти V0 мишени при этом состоянии источника, потом точно ±25 кодов
            rough = []
            for c in range(0, 256, 3):
                set_codes(b, tgt, c, pin_code)
                rough.append(b.meas(10000, 2000))
            p = np.array([r[KEY(tgt)] / r["N"] for r in rough])
            c0 = int(np.array(range(0, 256, 3))[np.argmin(np.abs(p - 0.5))])
            rows = []
            for c in range(max(0, c0 - 25), min(255, c0 + 25) + 1):
                set_codes(b, tgt, c, pin_code)
                rows.append(b.meas(P["clamp_N"], 1000))
            ps = np.mean([r[KEY(src)] / r["N"] for r in rows])
            # сдвигает ли выход источника сам вывод ЦАП мишени (если R_c подключён прямо на ЦАП без R_s)
            # (всегда при одном и том же коде 128, чтобы разница была только от состояния источника)
            set_codes(b, tgt, 128, pin_code)
            vd = b._kv(b._cmd(f"vd 1 {P['cal_n']}", "VD", timeout=30))
            clamp[f"{tgt}|{src}={s_state}"] = dict(target=tgt, source=src, src_state=s_state, src_code=pin_code,
                                                   src_P1=float(ps), rough=rough, rows=rows,
                                                   vd_tgt_mV=(vd["mvA_x100"] if tgt == "A" else vd["mvB_x100"]) / 100,
                                                   vd_code=c0)
            log(f"  {tgt} при {src}={s_state}: V0 ≈ код {c0}, P({src}=1) = {ps:.3f}")
            if (s_state == 1 and ps < 0.98) or (s_state == 0 and ps > 0.02):
                log(f"  ВНИМАНИЕ: источник {src} зажат плохо (P={ps:.3f}). Проверьте, что код {pin_code} уводит его за край сигмоиды")
    save(D, "clamp", clamp)

    # рабочая точка h = 0: середина между двумя зажатыми V0 каждого бита, в мВ → ближайший код
    cal_map = CalMap(cal)
    mid = {}
    for tgt in "AB":
        v = []
        for s in (0, 1):
            c = clamp[f"{tgt}|{other(tgt)}={s}"]
            x = cal_map.mv(tgt, [r["a" if tgt == "A" else "b"] for r in c["rows"]])
            pp = np.array([r[KEY(tgt)] / r["N"] for r in c["rows"]])
            v.append(v0_interp(x, pp))
        mid[tgt] = cal_map.code(tgt, 0.5 * (v[0] + v[1]))
    meta["mid_code"] = mid
    save(D, "meta", meta)
    log(f"  рабочая точка h≈0: A код {mid['A']}, B код {mid['B']}")

    log("4/6 свободная пара у h≈0: совместная статистика и сырые записи")
    b.set(mid["A"], mid["B"], 0.1)
    free = [b.meas(P["free_N"], 50000) for _ in range(P["free_reps"])]   # Δt = 50 мкс ≈ 5τ: отсчёты почти независимы
    save(D, "free", free)
    caps = []
    for rep in range(P["caps"]):
        c = b.cap(400000, 1000)
        name = f"cap_free_r{rep}"
        np.save(os.path.join(D, name + "_a.npy"), c.pop("a_bits"))
        np.save(os.path.join(D, name + "_b.npy"), c.pop("b_bits"))
        c["name"] = name
        caps.append(c)
    save(D, "captures", caps)

    log("5/6 условные сигмоиды: мишень развёртывается, источник свободен у своей h≈0")
    cond = {}
    for tgt in "BA":
        src = other(tgt)
        cs = [clamp[f"{tgt}|{src}={s}"]["vd_code"] for s in (0, 1)]
        lo, hi = max(0, min(cs) - 25), min(255, max(cs) + 25)
        rows = []
        for c in range(lo, hi + 1):
            set_codes(b, tgt, c, mid[src])
            rows.append(b.meas(P["cond_N"], P["cond_dt"]))
        cond[tgt] = dict(target=tgt, source=src, src_code=mid[src], rows=rows)
    save(D, "cond", cond)

    if P["grid"]:
        log("6/6 сетка смещений 5×5 вокруг h≈0 (проверка, что J не зависит от h)")
        grid = []
        offs = [-8, -4, 0, 4, 8]
        for da in offs:
            for db in offs:
                ca, cb = int(np.clip(mid["A"] + da, 0, 255)), int(np.clip(mid["B"] + db, 0, 255))
                b.set(ca, cb, 0.02)
                grid.append(b.meas(50000, 20000))
        save(D, "grid", grid)
    else:
        log("6/6 сетка смещений пропущена (быстрый режим)")

    meta["t_end"] = time.time()
    save(D, "meta", meta)
    return D


# ---------------------------------------------------------------- анализ
class CalMap:
    """Код ЦАП ↔ мВ на выводе по калибровке vd. Немонотонные точки сглаживаются накопительным максимумом."""

    def __init__(self, cal):
        self.c = np.array([r["code"] for r in cal], float)
        self.v = {"A": np.maximum.accumulate(np.array([r["mvA"] for r in cal])),
                  "B": np.maximum.accumulate(np.array([r["mvB"] for r in cal]))}

    def mv(self, lab, codes):
        return np.interp(np.asarray(codes, float), self.c, self.v[lab])

    def code(self, lab, mv):
        return int(self.c[np.argmin(np.abs(self.v[lab] - mv))])


def v0_interp(x, p):
    """Грубый V0: линейная интерполяция там, где P пересекает 0.5."""
    o = np.argsort(x)
    x, p = np.asarray(x)[o], np.asarray(p)[o]
    i = np.flatnonzero((p[:-1] - 0.5) * (p[1:] - 0.5) <= 0)
    if len(i) == 0:
        return float(x[np.argmin(np.abs(p - 0.5))])
    i = i[0]
    if p[i] == p[i + 1]:
        return float(x[i])
    return float(x[i] + (0.5 - p[i]) * (x[i + 1] - x[i]) / (p[i + 1] - p[i]))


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


def analyze_pair(D, make_figs=True):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    meta, cal, clamp = load(D, "meta"), load(D, "cal"), load(D, "clamp")
    free, caps, cond, grid = load(D, "free"), load(D, "captures") or [], load(D, "cond"), load(D, "grid")
    cm = CalMap(cal)
    R = {"R_c": meta.get("R_c"), "R_s": meta.get("R_s"), "dir": meta.get("dir")}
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
                               dac_pin_shift_mV=fits[1]["vd_tgt_mV"] - fits[0]["vd_tgt_mV"])

    # --- теория
    vs, Rs, Rc = meta.get("vswing_mV"), meta.get("R_s"), meta.get("R_c")
    R["theory"] = {}
    for tgt in "AB":
        src = other(tgt)
        linked = meta.get("dir") in ("both", f"{src}{tgt}")
        th = None
        if vs and Rs is not None and Rc:
            if not linked or math.isinf(Rc):
                th = dict(dV0_mV=0.0, J=0.0)
            else:
                d = -vs * Rs / Rc
                th = dict(dV0_mV=d, J=d / (2 * R["clamp"][tgt]["VT_mV"]))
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
        R["xcorr"] = dict(lag_us=lag_us.tolist(), xc=xc.tolist(), rho0=float(xc[kmax]),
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

    with open(os.path.join(D, "results.json"), "w") as f:
        json.dump(R, f, indent=1, default=float)
    if make_figs:
        figs_pair(D, R, plt)
    write_report_pair(D, meta, R)
    return R


def figs_pair(D, R, plt):
    F = os.path.join(D, "fig"); os.makedirs(F, exist_ok=True)
    clamp, cal = load(D, "clamp"), load(D, "cal")
    cm = CalMap(cal)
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
        ax.plot(x["lag_us"], x["xc"], color="#111827")
        ax.axvline(0, color="gray", lw=.5); ax.axhline(0, color="gray", lw=.5)
        ax.set_xlabel("сдвиг, мкс (>0: A позже B)"); ax.set_ylabel("corr(A(t+Δ), B(t))")
        ax.set_title(f"ρ(0) = {x['rho0']:+.3f}, пик {x['peak']:+.3f} при {x['peak_lag_us']:+.1f} мкс, асимметрия {x['asym']:+.2f}")
        fig.tight_layout(); fig.savefig(os.path.join(F, "xcorr.png"), dpi=110); plt.close(fig)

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
         f"R_s = {fmt_ohm(meta.get('R_s'))}, направление {meta.get('dir')}, размах выхода "
         f"{meta.get('vswing_mV') or '?'} мВ. Режим {meta.get('mode')}. {meta.get('note', '')}", "",
         "| мишень ← источник | ΔV0 зажатый, мВ | V_T, мВ | J зажатый | J теория | ΔV0 условный, мВ | условный / зажатый | сдвиг вывода ЦАП, мВ |",
         "|---|---|---|---|---|---|---|---|"]
    for tgt in "BA":
        c = R["clamp"][tgt]; th = R["theory"].get(tgt); cd = (R.get("cond") or {}).get(tgt, {})
        L.append(f"| {tgt} ← {c['source']} | {c['dV0_mV']:+.1f} ± {c['ddV0_mV']:.1f} | {c['VT_mV']:.1f} | "
                 f"{c['J']:+.3f} ± {c['dJ']:.3f} | {('%+.3f' % th['J']) if th else '—'} | "
                 f"{('%+.1f' % cd['dV0_mV']) if 'dV0_mV' in cd else '—'} | "
                 f"{('%.2f' % cd['ratio_to_clamp']) if 'ratio_to_clamp' in cd else '—'} | {c['dac_pin_shift_mV']:+.1f} |")
    if "free" in R:
        f, im = R["free"], R["inst_model"]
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
    if "cond" in R:
        L += ["", "Взаимность: наклон ⟨m_источника⟩ по напряжению мишени (у односторонней связи ≈ 0):", ""]
        for tgt in "BA":
            cd = R["cond"][tgt]
            L.append(f"- двигаем {tgt}: d⟨m_{cd['source']}⟩/dV = {cd['dmS_dVT_per_V']:+.3f} ± {cd['ddmS_dVT_per_V']:.3f} 1/В")
    if "grid" in R:
        L += ["", f"Сетка 5×5: средний J_eff = {R['grid']['J_mean']:+.4f}, разброс {R['grid']['J_spread']:.4f}, "
                  f"χ²/ndf = {R['grid']['chi2_ndf']:.2f} (≈1, если J не зависит от смещений)"]
    L += ["", "![](fig/clamp_cond.png)", "![](fig/xcorr.png)"] + (["![](fig/grid.png)"] if "grid" in R else [])
    open(os.path.join(D, "report.md"), "w").write("\n".join(L) + "\n")


# ---------------------------------------------------------------- сводка по многим R
SUMMARY_FIELDS = ["run", "date", "bit_A", "bit_B", "R_c", "R_s", "dir", "vswing_mV",
                  "dV0_B_mV", "J_clamp_BA", "J_theory_BA", "dV0_A_mV", "J_clamp_AB", "J_theory_AB",
                  "J_eff", "dJ_eff", "rho", "atanh_rho", "J_inst", "eta", "xc_peak_lag_us", "xc_asym",
                  "J_grid", "grid_chi2", "note", "path"]


def summary_row(D, root):
    meta, R = load(D, "meta"), load(D, "results")
    f = R.get("free", {})
    th = R.get("theory", {})
    return {
        "run": os.path.basename(os.path.normpath(D)), "date": meta.get("date", ""),
        "bit_A": meta.get("bit_A"), "bit_B": meta.get("bit_B"), "R_c": fmt_ohm(meta.get("R_c")),
        "R_s": fmt_ohm(meta.get("R_s")), "dir": meta.get("dir"), "vswing_mV": meta.get("vswing_mV") or "",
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
        "J_grid": f"{R['grid']['J_mean']:+.4f}" if "grid" in R else "",
        "grid_chi2": f"{R['grid']['chi2_ndf']:.2f}" if "grid" in R else "",
        "note": meta.get("note", ""), "path": os.path.relpath(D, root),
    }


def summarize_runs(dirs, out_png, out_md):
    """J от R по нескольким прогонам: подгонка ΔV0 = −ΔV_out·R_s'/R_c (+ паразитный сдвиг) и график."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    pts = []
    for D in dirs:
        meta, R = load(D, "meta"), load(D, "results")
        if not (meta and R):
            continue
        Rc = meta.get("R_c")
        pts.append(dict(D=D, Rc=Rc, g=0.0 if (Rc is None or math.isinf(Rc)) else 1 / Rc, meta=meta, R=R))
    if not pts:
        return None
    pts.sort(key=lambda p: p["g"])
    res = {}
    fig, ax = plt.subplots(1, 2, figsize=(12, 4.5))
    for tgt, col in (("B", "#dc2626"), ("A", "#2563eb")):
        g = np.array([p["g"] for p in pts]) * 1e3                  # 1/R в 1/кОм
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
            # k [мВ·кОм] = −ΔV_out·R_s' → R_s' = −k/ΔV_out
            vs = pts[0]["meta"].get("vswing_mV")
            res[tgt] = dict(slope_mV_kOhm=float(k), dslope=float(np.sqrt(cov[0, 0])), offset_mV=float(c0),
                            doffset=float(np.sqrt(cov[1, 1])),
                            Rs_eff_kOhm=float(-k / vs) if vs else None)
        ax[1].plot(g, J, "o", color=col, label=f"J зажатый, мишень {tgt}")
    Je = np.array([p["R"].get("free", {}).get("J_eff", np.nan) for p in pts])
    dJe = np.array([p["R"].get("free", {}).get("dJ_eff", np.nan) for p in pts])
    Ji = np.array([p["R"].get("inst_model", {}).get("J_eff", np.nan) for p in pts])
    gk = np.array([p["g"] for p in pts]) * 1e3
    ax[1].errorbar(gk, Je, dJe, fmt="s", color="#111827", label="J_eff свободной пары")
    ax[1].plot(gk, Ji, "^", mfc="none", color="#6b7280", label="мгновенная модель")
    ax[0].set_xlabel("1/R_c, 1/кОм"); ax[0].set_ylabel("ΔV0 зажатый, мВ"); ax[0].legend(); ax[0].axhline(0, color="gray", lw=.5)
    ax[1].set_xlabel("1/R_c, 1/кОм"); ax[1].set_ylabel("J"); ax[1].legend(fontsize=8); ax[1].axhline(0, color="gray", lw=.5)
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
        L.append(f"- мишень {tgt}: ΔV0 = ({r['slope_mV_kOhm']:+.0f} ± {r['dslope']:.0f}) мВ·кОм / R_c "
                 f"{r['offset_mV']:+.1f} ± {r['doffset']:.1f} мВ"
                 + (f"; отсюда R_s' = R_s + R_ЦАП = {r['Rs_eff_kOhm']:.2f} кОм" if r.get("Rs_eff_kOhm") else ""))
    L += ["", f"![](" + os.path.basename(out_png) + ")"]
    open(out_md, "w").write("\n".join(L) + "\n")
    return res


# ---------------------------------------------------------------- имитатор стенда (для проверки без железа)
class FakeBench:
    """Подражает прошивке fromesp/bench для двух p-битов, связанных резистором.

    Модель: tanh-сигмоиды в мВ, ЦАП 12.94 мВ/код с небольшой нелинейностью. Источник S сдвигает порог мишени T
    на −k·ΔV_out·x_S в мВ ЦАП, k = R_s/R_c. Паразитная связь J_par добавляется к обоим. В свободном режиме meas
    берёт отсчёты из стационарного распределения с эффективностью η (запаздывание отклика), cap — из цепочки
    с конечным τ, где запаздывание возникает само.
    """

    def __init__(self, R_c, R_s=10e3, direction="AB", vswing=3500.0, V0=(1639., 1645.), VT=(89., 79.),
                 J_par=-0.09, eta=0.6, tau_us=10.0, seed=1):
        self.rng = np.random.default_rng(seed)
        self.k = 0.0 if math.isinf(R_c) else R_s / R_c
        self.dir = direction
        self.vs = vswing
        self.V0, self.VT = np.array(V0), np.array(VT)
        self.Jpar, self.eta, self.tau = J_par, eta, tau_us
        self.a = self.b_ = 128
        cc = np.arange(256)
        self.mvtab = cc * 11.9 + 80 + 6 * np.sin(cc / 7.0)

    # --- модель
    def _mv(self, c):
        return self.mvtab[int(c)]

    def _shift(self, tgt):     # сдвиг V0 мишени (мВ ЦАП) при выходе источника = 1 относительно 0
        linked = self.dir == "both" or self.dir == ("AB" if tgt == 1 else "BA")
        return -self.k * self.vs if linked else 0.0

    def _p1(self, tgt, v, s_state, eta=1.0):
        d = self._shift(tgt) * eta
        h = (self.V0[tgt] + d * (s_state - 0.5) - v) / self.VT[tgt]   # tgt: 0=A, 1=B
        h += self.Jpar * (2 * s_state - 1) * eta
        return 0.5 * (1 + math.tanh(h))

    def _pinned(self, c):
        return c <= 5 or c >= 250

    def _stationary(self, eta):
        va, vb = self._mv(self.a), self._mv(self.b_)
        pA = [self._p1(0, va, s, eta) for s in (0, 1)]
        pB = [self._p1(1, vb, s, eta) for s in (0, 1)]
        P = np.zeros((2, 2))
        if self._pinned(self.a):
            xa = 1 if self.a <= 5 else 0
            P[xa, 1] = pB[xa]; P[xa, 0] = 1 - pB[xa]
            return P
        if self._pinned(self.b_):
            xb = 1 if self.b_ <= 5 else 0
            P[1, xb] = pA[xb]; P[0, xb] = 1 - pA[xb]
            return P
        # мгновенный J в стационарном распределении (Гиббс по 4 состояниям), с ослаблением η
        return stationary_gibbs(pA, pB)

    # --- команды прошивки
    def set(self, a, b, settle=0.0):
        self.a, self.b_ = int(a), int(b)

    def _cmd(self, line, key, timeout=0):
        n = int(line.split()[-1])
        va, vb = self._mv(self.a), self._mv(self.b_)
        noise = lambda: self.rng.normal(0, 2.0 / math.sqrt(max(n, 1)))
        return f"VD a={self.a} b={self.b_} mvA_x100={int(100 * (va + noise()))} mvB_x100={int(100 * (vb + noise()))} n={n}"

    @staticmethod
    def _kv(line):
        d = {}
        for tok in line.split()[1:]:
            if "=" in tok:
                k, v = tok.split("=", 1)
                d[k] = int(v)
        return d

    def meas(self, N, dt_ns):
        free = not (self._pinned(self.a) or self._pinned(self.b_))
        P = self._stationary(self.eta if free else 1.0)
        neff = int(max(1, N * min(1.0, dt_ns / 1000 / (2 * self.tau))))
        c = self.rng.multinomial(neff, [P[0, 0], P[0, 1], P[1, 0], P[1, 1]]) * (N / neff)
        n1, n2, n11 = int(c[2] + c[3]), int(c[1] + c[3]), int(c[3])
        return dict(a=self.a, b=self.b_, N=int(N), dt_ns=int(dt_ns), n1=n1, n2=n2, n11=n11, f1=0, f2=0, e1=0, e2=0,
                    cyc=int(N * max(dt_ns, 150) * 0.24), late=0, glitch=0)

    def cap(self, N, dt_ns):
        dt_us = max(dt_ns, 150) / 1000
        pu = dt_us / self.tau
        va, vb = self._mv(self.a), self._mv(self.b_)
        pA = [self._p1(0, va, s) for s in (0, 1)]
        pB = [self._p1(1, vb, s) for s in (0, 1)]
        ua = self.rng.random(N) < pu; ub = self.rng.random(N) < pu
        ra = self.rng.random(N); rb = self.rng.random(N)
        A = np.zeros(N, np.uint8); B = np.zeros(N, np.uint8)
        xa, xb = 0, 0
        for i in range(N):
            if ua[i]:
                xa = 1 if ra[i] < pA[xb] else 0
            if ub[i]:
                xb = 1 if rb[i] < pB[xa] else 0
            A[i] = xa; B[i] = xb
        return dict(a=self.a, b=self.b_, N=N, dt_ns=dt_ns, cyc=int(N * dt_us * 240), late=0, e1=0, e2=0, glitch=0,
                    a_bits=A, b_bits=B)
