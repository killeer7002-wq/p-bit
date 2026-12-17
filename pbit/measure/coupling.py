#!/usr/bin/env python3
"""Два p-бита, связанные резистором: съём, анализ, сводка по нескольким R.

Запуск: python3 -m pbit (команды couple, couple-analyze, couple-summary). План и схема: docs/plans/coupling_plan.md.

Обозначения
  x ∈ {0,1}  состояние выхода, m = 2x − 1 ∈ {−1,+1}  изинговый спин.
  Выход бита инвертирует: выше напряжение порога → реже 1. Поэтому для бита T
      P(T=1 | S=s) = ½·(1 − tanh((V − V0(s)) / V_T)),
      V0(s) = V0mid + ΔV0·m_s/2   →   h_T = (V0mid − V)/V_T,   J_TS = ΔV0 / (2·V_T).
  ΔV0 = V0(S=1) − V0(S=0) — сдвиг сигмоиды T, когда выход источника S стоит в 1 против 0.
  Все напряжения в мВ на выводе ЦАП (калибровка встроенным АЦП, как в bench_measure).

Теория (pbit.analysis.coupling.theory_gain), R_out — резистор, через который выход S выведен с платы (R14, 10 кОм):
  node = "sig": выход S → (R_out + R_c) → вход шума компаратора T (+), шум приходит туда же через R_s (R10 = 10 кОм)
      ΔV0_theory = +ΔV_out · R_s / (R_s + R_out + R_c)      связь ферромагнитная (схема two_pbits, вариант v1)
  node = "th": выход S → (R_out + R_c) → узел порога T, ЦАП → R_s → тот же узел
      ΔV0_theory = −ΔV_out · R_s / (R_out + R_c)            связь антиферромагнитная
  J_theory = ΔV0_theory / (2·V_T), V_T в тех же единицах ЦАП и при том же R_c.

Свободная пара (оба бита переключаются сами) у точки h = 0:
      J_eff = ¼·ln(P11·P00 / (P10·P01))   (лог-отношение шансов, верно при любых ⟨m⟩)
      ρ = corr(x_A, x_B),  при ⟨m⟩ = 0  ρ = tanh(J_eff)
  Мгновенная модель (бит отвечает на вход соседа сразу) предсказывает J_eff из «зажатых» сигмоид.
  Отношение η = J_eff / J_inst показывает, сколько статического веса доживает до динамики.
"""
import math, os, time
import numpy as np

from pbit.util import parse_ohm, fmt_ohm, save, v0_interp, cal_ok, cal_quality, usable_cal  # noqa: F401 (parse_ohm, fmt_ohm — для команд)

F_CPU = 240e6
PIN_HI_CODE, PIN_LO_CODE = 0, 255     # код ЦАП, которым «зажимаем» выход источника: 0 → выход 1, 255 → выход 0


# ---------------------------------------------------------------- утилиты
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
    "quick": dict(cal_n=300, clamp_N=30000, free_reps=1, free_N=100000, caps=1, cond_N=20000, cond_dt=10000, grid=False,
                  joint_N=200000),
    "full": dict(cal_n=1000, clamp_N=50000, free_reps=3, free_N=200000, caps=2, cond_N=50000, cond_dt=10000, grid=True,
                 joint_N=400000),
}


def tune_mid(b, mid, log=print, VT_codes=7.0, tol=0.08, iters=8, N=40000, dt_ns=50000):
    """Подстройка кодов, пока у свободной пары |⟨m_A⟩|, |⟨m_B⟩| < tol.
    m ≈ −tanh((code − code0)/VT_codes) → шаг code += atanh(m)·VT_codes (с ослаблением 0.7)."""
    mid = dict(mid); hist = []
    for it in range(iters):
        b.set(mid["A"], mid["B"], 0.05)
        r = b.meas(N, dt_ns)
        m = {"A": 2 * r["n1"] / r["N"] - 1, "B": 2 * r["n2"] / r["N"] - 1}
        hist.append(dict(a=mid["A"], b=mid["B"], mA=m["A"], mB=m["B"]))
        log(f"  подстройка {it + 1}: коды A {mid['A']}, B {mid['B']} → ⟨m_A⟩ = {m['A']:+.3f}, ⟨m_B⟩ = {m['B']:+.3f}")
        if max(abs(m["A"]), abs(m["B"])) < tol:
            break
        moved = False
        for lab in "AB":
            if abs(m[lab]) >= tol:
                step = int(round(0.7 * VT_codes * math.atanh(float(np.clip(m[lab], -0.97, 0.97)))))
                step = step or (1 if m[lab] > 0 else -1)
                new = int(np.clip(mid[lab] + step, 0, 255))
                moved |= new != mid[lab]
                mid[lab] = new
        if not moved:
            break
    best = min(hist, key=lambda h: max(abs(h["mA"]), abs(h["mB"])))   # лучшая из опробованных точек
    return {"A": best["a"], "B": best["b"]}, hist


def measure_pair(b, D, mode, meta, log=print):
    """Весь цикл съёма для одного значения R. meta: bit_A, bit_B, R_c, R_s, dir, vswing_mV, note."""
    P = dict(PLANS[mode])
    if meta.get("grid") is not None:
        P["grid"] = meta["grid"]
    os.makedirs(D, exist_ok=True)
    meta = dict(meta, mode=mode, t_start=time.time(), date=time.strftime("%Y-%m-%d %H:%M"), fw=getattr(b, "fw_version", "bench v1"),
                kind="coupling")
    save(D, "meta", meta)

    log("1/6 калибровка ЦАП через АЦП (0…255)")
    cal = []
    for c in range(0, 256):
        b.set(c, c, 0.005)
        r = b._kv(b._cmd(f"vd 1 {P['cal_n']}", "VD", timeout=30))
        cal.append(dict(code=c, mvA=r["mvA_x100"] / 100, mvB=r["mvB_x100"] / 100))
    q = cal_quality(cal)
    log(f"  наклон A {q['A']['slope']:.2f} мВ/код (разброс {q['A']['rms']:.0f} мВ), B {q['B']['slope']:.2f} мВ/код (разброс {q['B']['rms']:.0f} мВ)")
    if cal_ok(cal):
        if not (meta.get("sim") or getattr(b, "is_fake", False)):
            from pbit.paths import DATA
            save(DATA, "dac_cal", cal)          # годная калибровка ЦАП пригодится прогонам без C5/C5′
        meta["cal_source"] = "своя (vd)"
    else:
        save(D, "cal_raw", cal)
        cal, meta["cal_source"] = usable_cal(cal, D)
        log(f"  АЦП не видит ЦАП (без C5/C5′ чтение вывода отключает ЦАП) — калибровка: {meta['cal_source']}")
    meta["vd_valid"] = meta["cal_source"].startswith("своя")
    save(D, "cal", cal)
    save(D, "meta", meta)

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

    # рабочая точка h = 0: середина между двумя зажатыми V0 каждого бита. Считаем прямо в кодах ЦАП:
    # передаточная ЦАП линейна, и так рабочая точка не зависит от калибровки.
    mid = {}
    for tgt in "AB":
        v = []
        for s in (0, 1):
            c = clamp[f"{tgt}|{other(tgt)}={s}"]
            x = [r["a" if tgt == "A" else "b"] for r in c["rows"]]
            pp = np.array([r[KEY(tgt)] / r["N"] for r in c["rows"]])
            v.append(v0_interp(x, pp))
        mid[tgt] = int(round(0.5 * (v[0] + v[1])))
    log(f"  рабочая точка по зажатым сигмоидам: A код {mid['A']}, B код {mid['B']}")
    meta["mid_code_static"] = dict(mid)
    # Когда источник переключается сам, мишень видит не чистые «0» и «1» его выхода, а его аналоговый выход
    # с конечной скоростью нарастания (LM358 ≈ 0.5 В/мкс): средний вклад источника не равен середине между
    # зажатыми состояниями, и мишень уезжает от h≈0. Поэтому доводим коды по свободной паре до ⟨m⟩≈0.
    mid, tune = tune_mid(b, mid, log)
    meta["mid_code"], meta["mid_tune"] = mid, tune
    save(D, "meta", meta)
    log(f"  рабочая точка h≈0: A код {mid['A']}, B код {mid['B']}")

    log("4/6 свободная пара у h≈0: совместная статистика и сырые записи")
    b.set(mid["A"], mid["B"], 0.1)
    free = [b.meas(P["free_N"], 50000) for _ in range(P["free_reps"])]   # Δt = 50 мкс ≈ 5τ: отсчёты почти независимы
    save(D, "free", free)
    mA = np.mean([2 * r["n1"] / r["N"] - 1 for r in free]); mB = np.mean([2 * r["n2"] / r["N"] - 1 for r in free])
    log(f"  ⟨m_A⟩ = {mA:+.3f}, ⟨m_B⟩ = {mB:+.3f}")
    if max(abs(mA), abs(mB)) > 0.6:
        log("  ВНИМАНИЕ: рабочая точка далеко от h≈0 (|⟨m⟩| > 0.6): J_eff всё равно верен, но ошибка больше")
    caps = []
    for rep in range(P["caps"]):
        c = b.cap(400000, 1000)
        name = f"cap_free_r{rep}"
        np.save(os.path.join(D, name + "_a.npy"), c.pop("a_bits"))
        np.save(os.path.join(D, name + "_b.npy"), c.pop("b_bits"))
        c["name"] = name
        caps.append(c)
    save(D, "captures", caps)
    # совместные состояния обоих битов, почти независимые отсчёты (Δt = 50 мкс ≈ 5τ): 400 000 пар за 20 с.
    # Оба бита читаются одним чтением регистра, так что пара (A, B) — строго одновременная.
    jc = b.cap(P["joint_N"], 50000)
    np.save(os.path.join(D, "joint_dt50us_a.npy"), jc.pop("a_bits"))
    np.save(os.path.join(D, "joint_dt50us_b.npy"), jc.pop("b_bits"))
    jc["name"] = "joint_dt50us"
    save(D, "joint", jc)
    log(f"  записано {jc['N']} совместных состояний (A,B) с шагом 50 мкс")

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


