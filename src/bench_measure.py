#!/usr/bin/env python3
"""Съём данных с двух p-битов через прошивку fromesp/bench.

Библиотека: класс Bench (обмен с прошивкой) и measure() (весь цикл съёма).
Запуск — через src/pbit.py.
"""
import argparse, json, os, sys, time
import numpy as np
import serial


class Bench:
    def __init__(self, port, baud=921600):
        self.s = serial.Serial(port, baud, timeout=2)
        time.sleep(0.3)
        self.s.reset_input_buffer()
        for _ in range(10):
            self.s.write(b"ping\n")
            if self._readline(1.0) == "PONG":
                break
        else:
            raise RuntimeError("нет ответа от прошивки bench")
        self.s.reset_input_buffer()

    def _readline(self, timeout=10.0):
        self.s.timeout = timeout
        return self.s.readline().decode(errors="replace").strip()

    def _cmd(self, line, key, timeout=30.0):
        self.s.write((line + "\n").encode())
        t0 = time.time()
        while time.time() - t0 < timeout:
            l = self._readline(timeout)
            if l.startswith(key):
                return l
            if l.startswith("ERR"):
                raise RuntimeError(l)
        raise TimeoutError(line)

    @staticmethod
    def _kv(line):
        d = {}
        for tok in line.split()[1:]:
            if "=" in tok:
                k, v = tok.split("=", 1)
                d[k] = int(v)
        return d

    def set(self, a, b, settle=0.03):
        self._cmd(f"set {int(a)} {int(b)}", "OK set")
        time.sleep(settle)

    def filt(self, ns):
        self._cmd(f"filt {int(ns)}", "OK filt")

    def meas(self, N, dt_ns):
        return self._kv(self._cmd(f"meas {int(N)} {int(dt_ns)}", "MEAS", timeout=60))

    def pc(self, ms):
        return self._kv(self._cmd(f"pc {int(ms)}", "PC", timeout=ms / 1000 + 10))

    def cap(self, N, dt_ns):
        hdr = self._kv(self._cmd(f"cap {int(N)} {int(dt_ns)}", "CAP", timeout=60))
        chunks = []
        while True:
            l = self._readline(10)
            if l == "END":
                break
            chunks.append(l)
        raw = np.frombuffer(bytes.fromhex("".join(chunks)), dtype=np.uint8)
        s = np.stack([(raw >> (2 * k)) & 3 for k in range(4)], axis=1).reshape(-1)[: hdr["N"]]
        hdr["a_bits"] = (s & 1).astype(np.uint8)
        hdr["b_bits"] = ((s >> 1) & 1).astype(np.uint8)
        return hdr


def save(out, name, obj):
    with open(os.path.join(out, name + ".json"), "w") as f:
        json.dump(obj, f, indent=1)


def sweep(b, codes, N, dt, mode="both", fixed=None):
    rows = []
    for c in codes:
        if mode == "both":
            b.set(c, c)
        elif mode == "A":
            b.set(c, fixed)
        else:
            b.set(fixed, c)
        rows.append(b.meas(N, dt))
    return rows


def mvals(rows, key):
    return np.array([r[key] / r["N"] for r in rows])


def find_v0(rows, key):
    p = mvals(rows, key)
    codes = np.array([r["a"] if key == "n1" else r["b"] for r in rows])
    return int(codes[np.argmin(np.abs(p - 0.5))])


PLANS = {
    # стадия: параметры. quick ≈ 1 мин, full ≈ 13 мин
    "quick": dict(dac_reps=1, dac_narrow=True, fine_reps=1, rate=True, rate_short=True, glitch=False,
                  caps={1000: 1, 10000: 1}, caps_offset=False, xtalk=False, drift_min=0),
    "full": dict(dac_reps=2, dac_narrow=False, fine_reps=2, rate=True, rate_short=False, glitch=True,
                 caps={0: 3, 100: 3, 1000: 3, 10000: 3}, caps_offset=True, xtalk=True, drift_min=5),
}


def measure(b, out, mode="full", bits=("A", "B"), drift_min=None, log=print):
    """Полный цикл съёма в папку out. bits — номера битов на каналах A и B (None = канал пуст)."""
    P = dict(PLANS[mode])
    if drift_min is not None:
        P["drift_min"] = drift_min
    os.makedirs(out, exist_ok=True)
    meta = {"mode": mode, "bit_A": bits[0], "bit_B": bits[1], "t_start": time.time(),
            "date": time.strftime("%Y-%m-%d %H:%M"), "fw": "fromesp/bench v1",
            "wiring": "GPIO25->A in, GPIO26->B in, A out->GPIO34, B out->GPIO35"}
    save(out, "meta", meta)
    useA, useB = bits[0] is not None, bits[1] is not None

    log("1/7 грубая развёртка всей шкалы ЦАП")
    rows = sweep(b, range(0, 256, 2), 20000, 2000)
    save(out, "sweep_coarse", rows)
    v0a, v0b = find_v0(rows, "n1"), find_v0(rows, "n2")
    if not useA: v0a = v0b
    if not useB: v0b = v0a
    for lab, use, key in [("A", useA, "n1"), ("B", useB, "n2")]:
        p = mvals(rows, key)
        if use and not (p.max() > 0.9 and p.min() < 0.1):
            log(f"  ВНИМАНИЕ: канал {lab} не проходит от 0 до 1 (P от {p.min():.2f} до {p.max():.2f}): бит не подключён или V0 вне шкалы ЦАП")
    meta.update(v0a_code=v0a, v0b_code=v0b)
    log(f"  V0 ≈ код {v0a} (A), {v0b} (B)")
    lo, hi = max(0, min(v0a, v0b) - 30), min(255, max(v0a, v0b) + 30)

    log("2/7 калибровка ЦАП через АЦП")
    cal = []
    crange = range(max(0, lo - 2), min(255, hi + 2) + 1) if P["dac_narrow"] else range(60, 201)
    for rep in range(P["dac_reps"]):
        for c in crange:
            b.set(c, c, 0.02)
            r = b._kv(b._cmd("vd 1 2000", "VD", timeout=30)); r["rep"] = rep; cal.append(r)
    save(out, "dac_cal", cal)

    log("3/7 точные развёртки сигмоиды")
    fine = {}
    for rep in range(P["fine_reps"]):
        fine[f"up{rep}"] = sweep(b, range(lo, hi + 1), 100000, 1000)
        fine[f"down{rep}"] = sweep(b, range(hi, lo - 1, -1), 100000, 1000)
    save(out, "sweep_fine", fine)

    if P["xtalk"] and useA and useB:
        log("4/7 статическая наводка между каналами")
        xt = {"A_swept": sweep(b, range(0, 256, 4), 100000, 1000, "A", v0b),
              "B_swept": sweep(b, range(0, 256, 4), 100000, 1000, "B", v0a)}
        save(out, "xtalk", xt)

    log("5/7 опрос против PCNT")
    b.set(v0a, v0b, 0.1)
    rate = []
    dts = [0, 250, 1000, 10000, 100000] if P["rate_short"] else [0, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]
    for dt in dts:
        N = int(min(400000, max(20000, 0.3e9 / max(dt, 25))))
        rate.append(b.meas(N, dt))
    save(out, "rate_vs_dt", rate)
    if P["glitch"]:
        gl = []
        for ns in [0, 25, 50, 100, 200, 400, 800, 1600, 3200, 6400, 12000]:
            try:
                b.filt(ns)
            except Exception as e:
                log(f"  filt {ns}: {e}"); continue
            gl.append(b.pc(300))
        b.filt(0)
        save(out, "pcnt_glitch", gl)

    log("6/7 сырые записи у V0")
    b.set(v0a, v0b, 0.1)
    caps = []
    for dt, reps in P["caps"].items():
        for rep in range(reps):
            c = b.cap(400000, dt)
            name = f"cap_dt{dt}_r{rep}"
            np.save(os.path.join(out, name + "_a.npy"), c.pop("a_bits"))
            np.save(os.path.join(out, name + "_b.npy"), c.pop("b_bits"))
            c["name"] = name; caps.append(c)
    if P["caps_offset"]:
        for target in [0.2, 0.8]:
            ca = rows[int(np.argmin(np.abs(mvals(rows, "n1") - target)))]["a"] if useA else v0a
            cb = rows[int(np.argmin(np.abs(mvals(rows, "n2") - target)))]["b"] if useB else v0b
            b.set(ca, cb, 0.1)
            c = b.cap(400000, 1000)
            name = f"cap_p{int(target*10)}"
            np.save(os.path.join(out, name + "_a.npy"), c.pop("a_bits"))
            np.save(os.path.join(out, name + "_b.npy"), c.pop("b_bits"))
            c["name"] = name; caps.append(c)
    save(out, "captures", caps)

    if P["drift_min"] > 0:
        log(f"7/7 дрейф V0, {P['drift_min']:g} мин")
        dr = []
        t0 = time.time()
        codes = range(min(v0a, v0b) - 6, max(v0a, v0b) + 7)
        while time.time() - t0 < P["drift_min"] * 60:
            dr.append({"t": time.time() - t0, "rows": sweep(b, codes, 50000, 1000)})
        save(out, "drift", dr)

    meta["t_end"] = time.time()
    save(out, "meta", meta)
    return out


if __name__ == "__main__":
    sys.exit("Запускайте через src/pbit.py (см. README.md)")
