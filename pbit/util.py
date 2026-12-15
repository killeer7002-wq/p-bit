"""Мелкие общие функции: сопротивления, json в папке прогона, калибровка ЦАП."""
import json, math, os, re
import numpy as np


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
