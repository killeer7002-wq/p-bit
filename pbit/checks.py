"""Маленькие проверки с порогами. Каждая возвращает Check: имя, прошла ли, значение, порог, пояснение.

    from pbit import checks
    res = [checks.independent(-0.089, 0.002), checks.drift_small(2.9, 89)]
    checks.report(res)        # печатает ✓/✗; вернёт (сколько прошло, сколько всего)

ok = None означает «проверить нельзя» (нет данных) — такая проверка не считается ни пройденной, ни проваленной.
Новая проверка — это просто ещё одна функция здесь, которая возвращает Check(...).
"""
import json, math, os
from dataclasses import dataclass, asdict

import numpy as np


@dataclass
class Check:
    name: str
    ok: object          # True / False / None (нет данных)
    value: object = None
    limit: object = None
    msg: str = ""

    def __str__(self):
        mark = {True: "✓", False: "✗", None: "·"}[self.ok]
        return f"{mark} {self.name}: {self.msg}"


def _num(x):
    try:
        v = float(x)
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- проверки одного бита
def bit_switches(p, label="бит", lo=0.1, hi=0.9):
    """Доля единиц на развёртке проходит от >hi до <lo: бит живой и порог внутри шкалы ЦАП."""
    p = np.asarray(p, float)
    if p.size == 0:
        return Check(f"switches[{label}]", None, msg="нет развёртки")
    ok = bool(p.max() > hi and p.min() < lo)
    return Check(f"switches[{label}]", ok, (round(float(p.min()), 3), round(float(p.max()), 3)), (lo, hi),
                 f"P от {p.min():.2f} до {p.max():.2f}" + ("" if ok else " — не переключается на всей шкале"))


def drift_small(drift_mV, vt_mV, frac=0.25, label="бит"):
    """Дрейф порога за запись много меньше ширины сигмоиды V_T (иначе калибровку надо повторять)."""
    d, vt = _num(drift_mV), _num(vt_mV)
    if d is None or vt is None:
        return Check(f"drift[{label}]", None, msg="нет данных дрейфа (режим quick?)")
    r = d / vt
    return Check(f"drift[{label}]", r < frac, round(r, 3), frac, f"дрейф {d:.1f} мВ = {r:.0%} от V_T (порог {frac:.0%})")


def tanh_symmetric(asym, tol=0.25, label="бит"):
    """Отношение V_T слева/справа близко к 1, как у идеального tanh."""
    a = _num(asym)
    if a is None:
        return Check(f"symmetric[{label}]", None, msg="нет данных")
    return Check(f"symmetric[{label}]", abs(a - 1) <= tol, a, (1 - tol, 1 + tol),
                 f"asym = {a:.2f} (допуск 1 ± {tol})")


def tau_in_range(tau_us, lo=1.0, hi=100.0, label="бит"):
    """Время корреляции в разумных пределах для лавинного p-бита."""
    t = _num(tau_us)
    if t is None:
        return Check(f"tau[{label}]", None, msg="нет данных")
    return Check(f"tau[{label}]", lo <= t <= hi, t, (lo, hi), f"τ = {t:.2f} мкс (ожидаем {lo:g}…{hi:g})")


# ---------------------------------------------------------------- проверки пары
def independent(rho, sigma, k=2.0):
    """Два несвязанных бита независимы: |ρ| < k·σ."""
    r, s = _num(rho), _num(sigma)
    if r is None or s is None:
        return Check("independent", None, msg="нет данных по паре")
    return Check("independent", abs(r) < k * s, r, k * s,
                 f"ρ = {r:+.3f} ± {s:.3f} (порог |ρ| < {k:g}σ = {k * s:.3f})")


def v0_matched(v0a, v0b, vt, frac=0.25):
    """Пороги двух битов одной сети близки: |ΔV0| < frac·V_T, иначе паразитное смещение h."""
    a, b, t = _num(v0a), _num(v0b), _num(vt)
    if None in (a, b, t):
        return Check("v0_matched", None, msg="нет данных по паре")
    r = abs(a - b) / t
    return Check("v0_matched", r < frac, round(r, 3), frac, f"|ΔV0| = {abs(a - b):.1f} мВ = {r:.2f}·V_T (порог {frac})")


def coupling_significant(J, dJ, k=2.0):
    """Связь заметна: |J| > k·σ_J."""
    j, d = _num(J), _num(dJ)
    if j is None or d is None:
        return Check("coupling_significant", None, msg="нет данных")
    return Check("coupling_significant", abs(j) > k * d, j, k * d, f"J = {j:+.4f} ± {d:.4f}")


# ---------------------------------------------------------------- наборы проверок
def for_single_run(rows):
    """Стандартные проверки прогона measure по строкам реестра (pbit.registry.summarize)."""
    res = []
    for r in rows:
        lab = f"{r['channel']}:{r['bit']}"
        if "V0_mV" not in r:
            res.append(Check(f"switches[{lab}]", False, msg=r.get("note", "не переключается")))
            continue
        res.append(Check(f"switches[{lab}]", True, msg="бит переключается"))
        res.append(tau_in_range(r.get("tau_us"), label=lab))
        res.append(tanh_symmetric(r.get("asym"), label=lab))
        res.append(drift_small(r.get("drift_span_mV"), r.get("VT_mV"), label=lab))
    full = [r for r in rows if "V0_mV" in r]
    if len(full) == 2:
        res.append(independent(full[0].get("rho_partner"), full[0].get("rho_sigma")))
        vt = np.mean([float(r["VT_mV"]) for r in full])
        res.append(v0_matched(full[0]["V0_mV"], full[1]["V0_mV"], vt))
    return res


def for_coupling_run(row):
    return [coupling_significant(row.get("J_eff"), row.get("dJ_eff"))]


# ---------------------------------------------------------------- вывод
def report(checks, log=print):
    log("Проверки:")
    for c in checks:
        log(f"  {c}")
    done = [c for c in checks if c.ok is not None]
    n_ok = sum(bool(c.ok) for c in done)
    log(f"  итог: {n_ok} из {len(done)} пройдено" + (f", {len(checks) - len(done)} без данных" if len(done) < len(checks) else ""))
    return n_ok, len(done)


def save(checks, D):
    """checks.json в папке прогона."""
    with open(os.path.join(D, "checks.json"), "w") as f:
        json.dump([asdict(c) for c in checks], f, indent=1, ensure_ascii=False, default=str)
