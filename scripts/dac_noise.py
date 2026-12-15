#!/usr/bin/env python3
"""Шум ЦАП ESP32 (GPIO25/26) встроенным АЦП: σ, спектр, общий шум A/B, дрейф, установление — в единицах V_T и J.

Нужна прошивка dacnoise:   cd firmware && pio run -e dacnoise -t upload      (обратно: pio run -e bench -t upload)

Запуск:
  python3 -m pbit run dac_noise                         # оба ЦАП на коде 124 (≈ V0), ~3 мин
  python3 -m pbit run dac_noise --cross 36              # + провод GPIO25 → GPIO36: шум ЦАП A без шума АЦП
  python3 -m pbit run dac_noise --codes 40 124 220      # зависимость от кода
  python3 -m pbit run dac_noise --sim --slow-s 10       # проверка без ESP32 (имитатор)
  python3 -m pbit run dac_noise --analyze data/analysis/dac_noise/<папка>   # пересчитать

Что меряется и как читать — docs/guides/dac_noise.md.
"""
import argparse, glob, json, math, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # чтобы работал import pbit

import numpy as np                              # noqa: E402

from pbit.checks import Check, report           # noqa: E402
from pbit.log import experiment                 # noqa: E402
from pbit.paths import DATA, rel                # noqa: E402

PAD = {"A": 25, "B": 26}                        # выводы ЦАП (pbit::PIN_DAC_A/B)
ADC1_PINS = {32, 33, 34, 35, 36, 37, 38, 39}    # остальные АЦП-выводы ESP32 — АЦП2
FW = "dacnoise"


# ================================================================== связь с прошивкой
class NoiseBench:
    """Текстовые команды прошивки firmware/src/dacnoise: set, att, cal, adc, avg, step, ver."""

    def __init__(self, port, baud=921600):
        import serial
        try:
            self.s = serial.Serial(port, baud, timeout=2)
        except serial.SerialException as e:
            sys.exit(f"Порт {port} занят или недоступен ({e}). Закройте монитор PlatformIO; кто держит порт: fuser -v {port}")
        time.sleep(0.3)
        self.s.reset_input_buffer()
        for _ in range(10):
            self.s.write(b"ping\n")
            if self._readline(1.0) == "PONG":
                break
        else:
            sys.exit(f"На {port} не отвечает прошивка. Залейте: cd firmware && pio run -e {FW} -t upload")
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
                raise RuntimeError(f"{line}: {l}")
        raise TimeoutError(line)

    @staticmethod
    def _kv(line):
        d = {}
        for tok in line.split()[1:]:
            if "=" in tok:
                k, v = tok.split("=", 1)
                try:
                    d[k] = int(v)
                except ValueError:
                    d[k] = v
        return d

    def _until_end(self, timeout=20):
        out = []
        while True:
            l = self._readline(timeout)
            if l == "END":
                return out
            if l == "":
                raise TimeoutError("нет END")
            out.append(l)

    def version(self):
        self.s.write(b"ver\n")
        t0 = time.time()
        while time.time() - t0 < 1.5:
            l = self._readline(0.5)
            if l.startswith("VER"):
                return l[4:].strip()
            if l.startswith("ERR"):
                break
        return "?"

    def set(self, a, b):
        self._cmd(f"set {int(a)} {int(b)}", "OK set")

    def att(self, db):
        self._cmd(f"att {int(db)}", "OK att")

    def cal(self):
        """{unit: (raw[], mv[])} для текущего ослабления."""
        self.s.write(b"cal\n")
        tabs = {}
        while len(tabs) < 2:
            l = self._readline(5)
            if not l.startswith("CAL"):
                if l == "":
                    raise TimeoutError("cal")
                continue
            kv = self._kv(l)
            pts = [tuple(map(int, p.split(":"))) for p in str(kv["tab"]).split(",")]
            tabs[int(kv["unit"])] = (np.array([p[0] for p in pts], float), np.array([p[1] for p in pts], float), kv["ok"])
        return tabs

    def adc(self, N, dt_us, pins):
        hdr = self._kv(self._cmd(f"adc {int(N)} {int(dt_us)} " + " ".join(map(str, pins)), "ADC", timeout=120))
        hx = "".join(self._until_end())
        raw = np.frombuffer(bytes.fromhex(hx), dtype=">u2").astype(np.uint16)
        k = int(hdr["k"])
        hdr["raw"] = raw[: (len(raw) // k) * k].reshape(-1, k)
        return hdr

    def avg(self, n, pins):
        d = self._kv(self._cmd(f"avg {int(n)} " + " ".join(map(str, pins)), "AVG", timeout=30))
        k = d["k"]
        mean = np.array([d[f"s{j}"] / d["n"] for j in range(k)])
        sd = np.sqrt(np.maximum([d[f"q{j}"] / d["n"] - mean[j] ** 2 for j in range(k)], 0))
        return mean, sd

    def step(self, ch, c0, c1, tmax_ns, dstep_ns, reps, pin):
        hdr = self._kv(self._cmd(f"step {ch} {c0} {c1} {tmax_ns} {dstep_ns} {reps} {pin}", "STEP", timeout=10))
        rows = [self._kv(l) for l in self._until_end(timeout=60)]
        d = np.array([r["d_ns"] for r in rows], float)
        n = np.array([max(r["n"], 1) for r in rows], float)
        m = np.array([r["s"] for r in rows], float) / n
        sd = np.sqrt(np.maximum(np.array([r["q"] for r in rows], float) / n - m ** 2, 0))
        return dict(hdr=hdr, d_ns=d, mean_raw=m, sd_raw=sd, n=n)


class FakeNoiseBench:
    """Имитатор: ЦАП 12.9 мВ/код, собственный шум каждого ЦАП + общий для A и B (с 50 Гц) + медленный дрейф;
    АЦП ~0.8 мВ/код при 12 дБ, свой белый шум ~3 мВ на отсчёт, у АЦП1 и АЦП2 независимый. Установление RC 1.5 мкс."""

    def __init__(self, seed=3, white=(0.6, 0.7), common=0.35, mains=0.4, drift_mV_min=0.3, adc_noise=3.0):
        self.rng = np.random.default_rng(seed)
        self.code = [128, 128]
        self.white, self.common, self.mains, self.adc_noise = white, common, mains, adc_noise
        self.drift = drift_mV_min / 60.0               # мВ/с
        self.t = 0.0
        self.db = 12
        self.lsb = {12: 0.80, 6: 0.45}

    def version(self):
        return FW + " 1 (sim)"

    def set(self, a, b):
        self.code = [int(a), int(b)]

    def att(self, db):
        self.db = 12 if int(db) not in (6,) else 6

    def _v(self, ch, c=None):
        c = self.code[ch] if c is None else c
        return 80 + 12.9 * c + 4 * math.sin(c / 5.0) + (2.0 if ch else 0.0) + self.drift * self.t

    def cal(self):
        r = np.arange(0, 4097, 128, dtype=float).clip(max=4095)
        off = {12: 140.0, 6: 100.0}[self.db]
        return {u: (r, np.round(off + r * self.lsb[self.db] * (1 + 0.01 * u)), 1) for u in (1, 2)}

    def _mv2raw(self, mv, unit):
        off = {12: 140.0, 6: 100.0}[self.db]
        raw = (mv - off) / (self.lsb[self.db] * (1 + 0.01 * unit))
        raw = raw + self.rng.normal(0, self.adc_noise / self.lsb[self.db], np.shape(mv))
        return np.clip(np.round(raw), 0, 4095).astype(np.uint16)

    def _pink(self, n, rms):
        f = np.fft.rfftfreq(n)
        sp = (self.rng.normal(size=f.size) + 1j * self.rng.normal(size=f.size)) / np.sqrt(np.maximum(f, 1.0 / n))
        x = np.fft.irfft(sp, n)
        return x / x.std() * rms

    def adc(self, N, dt_us, pins):
        N = int(N) if N else 16000
        k = len(pins)
        N = min(N, 50000 // k)
        dt = max(dt_us, 12 * k) * 1e-6
        t = self.t + np.arange(N) * dt
        com = self.rng.normal(0, self.common, N) + self.mains * np.sin(2 * np.pi * 50 * t) + self._pink(N, 0.15)
        own = [self.rng.normal(0, self.white[c], N) + self._pink(N, 0.2) for c in (0, 1)]
        raw = np.zeros((N, k), np.uint16)
        for j, p in enumerate(pins):
            ch = 0 if p in (25, 36, 39) else 1          # провод --cross идёт к выводу A
            v = self._v(ch) + own[ch] + com
            raw[:, j] = self._mv2raw(v, 1 if p in ADC1_PINS else 2)
        self.t += N * dt + 2.0
        return dict(N=N, dt_us=dt_us, k=k, cyc=int(N * dt * 240e6), late=0, frame_cyc=k * 2400, att=self.db,
                    pins=",".join(map(str, pins)), raw=raw)

    def avg(self, n, pins):
        dt = n * len(pins) * 10e-6 + 0.005
        time.sleep(dt)
        self.t += dt
        m, s = [], []
        for p in pins:
            ch = 0 if p in (25, 36, 39) else 1
            unit = 1 if p in ADC1_PINS else 2
            v = self._v(ch) + self.rng.normal(0, math.hypot(self.white[ch], self.common) / math.sqrt(n))
            raw = (v - {12: 140.0, 6: 100.0}[self.db]) / (self.lsb[self.db] * (1 + 0.01 * unit))
            m.append(raw + self.rng.normal(0, self.adc_noise / self.lsb[self.db] / math.sqrt(n)))
            s.append(self.adc_noise / self.lsb[self.db])
        return np.array(m), np.array(s)

    def step(self, ch, c0, c1, tmax_ns, dstep_ns, reps, pin):
        d = np.arange(0, tmax_ns + 1, dstep_ns, dtype=float)
        lag = 1500.0                                     # ns: момент выборки внутри чтения
        v0, v1 = self._v(ch, c0), self._v(ch, c1)
        v = v1 + (v0 - v1) * np.exp(-(d + lag) / 1500.0)
        unit = 1 if pin in ADC1_PINS else 2
        raw = (v - {12: 140.0, 6: 100.0}[self.db]) / (self.lsb[self.db] * (1 + 0.01 * unit))
        noise = self.adc_noise / self.lsb[self.db]
        return dict(hdr=dict(read_ns=9000), d_ns=d, mean_raw=raw + self.rng.normal(0, noise / math.sqrt(reps), d.size),
                    sd_raw=np.full(d.size, noise), n=np.full(d.size, reps))


def find_port(p=None):
    if p:
        return p
    ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    if not ports:
        sys.exit("ESP32 не найдена: нет /dev/ttyUSB* и /dev/ttyACM*")
    return ports[0]


# ================================================================== съём
def unit_of(pin):
    return 1 if pin in ADC1_PINS else 2


def to_mv(raw, pin, cal):
    r, mv, _ = cal[unit_of(pin)]
    return np.interp(np.asarray(raw, float), r, mv)


def measure(dev, a, ex, D):
    pins = [PAD[c] for c in a.dacs] + ([a.cross] if a.cross else [])
    if len(pins) > 4:
        sys.exit("не больше 4 выводов за раз")
    meta = dict(fw=dev.version(), pins=pins, dacs=a.dacs, cross=a.cross, codes=a.codes, dt_us=a.dt_us, records=a.records,
                vt_mV=a.vt, vt_b_mV=a.vt_b or a.vt, tau_us=a.tau_us, note=a.note, time=time.strftime("%Y-%m-%d %H:%M:%S"))
    ex.fw = meta["fw"]
    ex.log(f"прошивка: {meta['fw']}; выводы {pins}" + (f" (GPIO{a.cross} — провод от GPIO25)" if a.cross else ""))
    if not str(meta["fw"]).startswith(FW):
        sys.exit(f"В ESP32 не та прошивка ({meta['fw']}). Залейте: cd firmware && pio run -e {FW} -t upload")

    cals, store = {}, {}
    for code in a.codes:
        dev.set(code, code)
        time.sleep(0.2)
        db = a.atten
        if db == "auto":
            dev.att(12); cal = dev.cal()
            m, _ = dev.avg(500, pins)
            vmax = max(to_mv(m[j], p, cal) for j, p in enumerate(pins))
            db = 6 if vmax < 1550 else 12            # 6 дБ точнее, но только до ~1.75 В
        dev.att(int(db))
        cal = dev.cal()
        cals[f"{code}_{db}"] = {str(u): [v[0].tolist(), v[1].tolist(), v[2]] for u, v in cal.items()}
        if not all(v[2] for v in cal.values()):
            ex.log("  ! в eFuse нет калибровки АЦП, мВ по умолчанию (Vref 1100): абсолютная шкала ±5 %, σ тоже")
        recs, dts = [], []
        for r in range(a.records):
            h = dev.adc(a.N, a.dt_us, pins)
            recs.append(h["raw"])
            dts.append(h["cyc"] / h["N"] / 240e6)
            if h.get("late"):
                ex.log(f"  ! запись {r}: {h['late']} опозданий из {h['N']} — увеличьте --dt-us")
        n = min(len(x) for x in recs)
        store[f"rec_{code}"] = np.stack([x[:n] for x in recs])
        store[f"dt_{code}"] = np.array(dts)
        mv = [to_mv(store[f"rec_{code}"][..., j].mean(), p, cal) for j, p in enumerate(pins)]
        ex.log(f"код {code}: ослабление {db} дБ, {a.records}×{n} кадров с шагом {np.mean(dts) * 1e6:.1f} мкс; "
               + ", ".join(f"GPIO{p} {v:.0f} мВ" for p, v in zip(pins, mv)))
        meta.setdefault("atten", {})[str(code)] = int(db)

    code0 = a.codes[0]
    db0 = meta["atten"][str(code0)]
    if a.slow_s > 0:
        dev.set(code0, code0); dev.att(db0); cal = dev.cal()
        ex.log(f"медленный дрейф: {a.slow_s:.0f} с средних по {a.slow_n} кадров (код {code0})")
        t0 = time.time(); ts, ms = [], []
        while time.time() - t0 < a.slow_s:
            m, _ = dev.avg(a.slow_n, pins)
            ts.append(time.time() - t0); ms.append([to_mv(m[j], p, cal) for j, p in enumerate(pins)])
        store["slow_t"] = np.array(ts); store["slow_mv"] = np.array(ms)

    if a.step:
        dev.att(db0); cal = dev.cal()
        for c in a.dacs:
            ch = 0 if c == "A" else 1
            for c0, c1 in ((code0, code0 + a.step_codes), (code0 + a.step_codes, code0)):
                dev.set(code0, code0)
                s = dev.step(ch, c0, c1, a.step_tmax_ns, a.step_dt_ns, a.step_reps, PAD[c])
                key = f"step_{c}_{c0}_{c1}"
                store[key + "_d"] = s["d_ns"]
                store[key + "_mv"] = to_mv(s["mean_raw"], PAD[c], cal)
                store[key + "_sd"] = to_mv(s["sd_raw"], PAD[c], cal) - to_mv(0, PAD[c], cal)
                meta.setdefault("steps", []).append(dict(dac=c, c0=c0, c1=c1, key=key, read_ns=s["hdr"].get("read_ns")))
        ex.log(f"ступеньки ЦАП ±{a.step_codes} кодов сняты")
        dev.set(code0, code0)

    meta["cal"] = cals
    np.savez_compressed(os.path.join(D, "raw.npz"), **store)
    json.dump(meta, open(os.path.join(D, "meta_dac.json"), "w"), indent=1, ensure_ascii=False)


# ================================================================== анализ
def allan(y, t0):
    """Неперекрывающаяся девиация Аллана ряда средних y (шаг t0 с)."""
    out_t, out_s = [], []
    m = 1
    while len(y) // m >= 4:
        yy = y[: (len(y) // m) * m].reshape(-1, m).mean(1)
        out_t.append(m * t0); out_s.append(math.sqrt(0.5 * np.mean(np.diff(yy) ** 2)))
        m *= 2
    return np.array(out_t), np.array(out_s)


def band(f, p, lo, hi):
    s = (f >= lo) & (f < hi)
    df = f[1] - f[0]
    return float(np.sum(p[s]) * df)


def step_times(d_ns, v, v_from, v_to):
    """t10, t50, t90 (мкс) и выброс в долях ступеньки по средней кривой."""
    y = (v - v_from) / (v_to - v_from)
    res = {}
    for q in (0.1, 0.5, 0.9):
        i = np.flatnonzero(y >= q)
        if len(i) == 0:
            res[f"t{int(q * 100)}_us"] = None
        elif i[0] == 0:
            res[f"t{int(q * 100)}_us"] = 0.0
        else:
            k = i[0]
            res[f"t{int(q * 100)}_us"] = float((d_ns[k - 1] + (q - y[k - 1]) * (d_ns[k] - d_ns[k - 1]) / (y[k] - y[k - 1])) / 1e3)
    res["overshoot"] = float(max(0.0, y.max() - 1))
    return res


def analyze(D, ex, vt=None, vt_b=None, tau_us=None):
    from scipy.signal import welch, csd
    meta = json.load(open(os.path.join(D, "meta_dac.json")))
    S = np.load(os.path.join(D, "raw.npz"))
    vt = vt or meta["vt_mV"]; vt_b = vt_b or meta.get("vt_b_mV") or vt; tau_us = tau_us or meta["tau_us"]
    pins, dacs, cross = meta["pins"], meta["dacs"], meta.get("cross")
    names = [f"ЦАП {c} (GPIO{PAD[c]}, АЦП2)" for c in dacs] + ([f"ЦАП A через GPIO{cross} (АЦП1)"] if cross else [])
    vt_of = {PAD["A"]: vt, PAD["B"]: vt_b, cross: vt}
    figd = os.path.join(D, "fig"); os.makedirs(figd, exist_ok=True)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    R = dict(codes={}, vt_mV=vt, vt_b_mV=vt_b, tau_us=tau_us, f_bit_kHz=1e-3 / (2 * math.pi * tau_us * 1e-6))
    fig, axs = plt.subplots(1, 2, figsize=(13, 4.5))
    for code in meta["codes"]:
        db = meta["atten"][str(code)]
        c = meta["cal"][f"{code}_{db}"]
        cal = {int(u): (np.array(v[0]), np.array(v[1]), v[2]) for u, v in c.items()}
        raw = S[f"rec_{code}"]                         # (записи, кадры, каналы)
        dt = float(np.mean(S[f"dt_{code}"])); fs = 1 / dt
        mv = np.stack([to_mv(raw[..., j], p, cal) for j, p in enumerate(pins)], -1)
        x = mv - mv.mean(1, keepdims=True)             # среднее убираем в каждой записи
        nrec, n, k = x.shape
        lsb_adc = float(np.mean(np.diff(cal[2][1]) / np.diff(cal[2][0])))
        nper = int(min(4096, n))
        ch = []
        F = None; P = []
        for j, p in enumerate(pins):
            f, pp = welch(x[:, :, j], fs=fs, nperseg=nper, axis=-1)
            pp = pp.mean(0); F = f; P.append(pp)
            sig = float(x[..., j].std())
            mains = math.sqrt(sum(band(f, pp, h - 3, h + 3) for h in (50, 100, 150)))
            ch.append(dict(pin=p, name=names[j], mean_mV=float(mv[..., j].mean()), sigma_mV=sig,
                           sigma_lt100Hz=math.sqrt(band(f, pp, 0.5, 100)), sigma_100_1k=math.sqrt(band(f, pp, 100, 1000)),
                           sigma_gt1k=math.sqrt(band(f, pp, 1000, fs / 2 + 1)), mains_mV=mains,
                           p2p_mV=float(np.percentile(x[..., j], 99.9) - np.percentile(x[..., j], 0.1))))
        pairs = []
        for i in range(k):
            for j in range(i + 1, k):
                cv = np.array([np.mean(x[r, :, i] * x[r, :, j]) for r in range(nrec)])
                vi, vj = x[..., i].var(), x[..., j].var()
                se = max(cv.std(ddof=1) / math.sqrt(nrec) if nrec > 1 else 0, math.sqrt(vi * vj / (nrec * n)))
                f, cs = csd(x[:, :, i], x[:, :, j], fs=fs, nperseg=nper, axis=-1)
                cs = cs.mean(0).real
                same = cross and {pins[i], pins[j]} == {PAD["A"], cross}
                pairs.append(dict(a=pins[i], b=pins[j], kind="один узел" if same else "разные ЦАП",
                                  cov_mV2=float(cv.mean()), se_mV2=float(se), corr=float(cv.mean() / math.sqrt(vi * vj)),
                                  cov_lt100Hz=band(f, cs, 0.5, 100), cov_gt100Hz=band(f, cs, 100, fs / 2 + 1)))
                if same:
                    axs[1].semilogx(f[1:], cs[1:], label=f"код {code}: Re CSD GPIO{pins[i]}×GPIO{pins[j]} (шум ЦАП A)")
                elif cross is None or cross not in (pins[i], pins[j]):
                    axs[1].semilogx(f[1:], cs[1:], label=f"код {code}: Re CSD A×B (общий шум)")
        for j, p in enumerate(pins):
            axs[0].loglog(F[1:], np.sqrt(P[j][1:]) * 1e3, label=f"код {code}: {names[j]}")
        # оценка собственного шума ЦАП
        est = {}
        for c in dacs:
            p = PAD[c]
            sig = next(q["sigma_mV"] for q in ch if q["pin"] == p)
            pr = next((q for q in pairs if q["kind"] == "один узел" and p in (q["a"], q["b"])), None)
            if pr:
                cov, se = pr["cov_mV2"], pr["se_mV2"]
                s = math.sqrt(max(cov, 0)); up = math.sqrt(max(cov, 0) + 2 * se)
                est[c] = dict(sigma_mV=s, upper_mV=up, method="взаимная корреляция двух АЦП (шум АЦП вычтен)",
                              adc_only_mV=math.sqrt(max(sig ** 2 - max(cov, 0), 0)))
            else:
                est[c] = dict(sigma_mV=sig, upper_mV=sig, method="один АЦП: шум ЦАП + шум АЦП (верхняя граница)",
                              adc_only_mV=None)
        R["codes"][str(code)] = dict(atten_dB=db, fs_Hz=fs, frames=n, records=nrec, adc_lsb_mV=lsb_adc,
                                     channels=ch, pairs=pairs, dac=est)
    axs[0].axhline(0, lw=0); axs[0].set_xlabel("частота, Гц"); axs[0].set_ylabel("мкВ/√Гц (АЦП + ЦАП)")
    axs[0].set_title("спектр шума на выводах"); axs[0].legend(fontsize=7); axs[0].grid(alpha=.3, which="both")
    axs[1].axhline(0, color="k", lw=.5); axs[1].set_xlabel("частота, Гц"); axs[1].set_ylabel("мВ²/Гц")
    axs[1].set_title("взаимный спектр: то, что видят оба канала"); axs[1].legend(fontsize=7); axs[1].grid(alpha=.3)
    fig.tight_layout(); fig.savefig(os.path.join(figd, "psd.png"), dpi=110); plt.close(fig)

    # ---- медленный дрейф
    if "slow_t" in S.files:
        t, m = S["slow_t"], S["slow_mv"]
        t0 = float(np.mean(np.diff(t))) if len(t) > 1 else 1
        fig, axs = plt.subplots(1, 2, figsize=(12, 4))
        R["slow"] = []
        for j, p in enumerate(pins):
            y = m[:, j]
            tt, ad = allan(y, t0)
            sl = float(np.polyfit(t, y, 1)[0] * 60) if len(t) > 2 else 0
            ad10 = float(np.interp(10, tt, ad)) if len(tt) and tt[-1] >= 10 else (float(ad[-1]) if len(ad) else None)
            R["slow"].append(dict(pin=p, duration_s=float(t[-1]), span_mV=float(y.max() - y.min()), slope_mV_min=sl,
                                  allan_10s_mV=ad10, allan_min_mV=float(ad.min()) if len(ad) else None))
            axs[0].plot(t, y - y[0], label=names[j]); axs[1].loglog(tt, ad, "o-", label=names[j])
        axs[0].set_xlabel("время, с"); axs[0].set_ylabel("ΔV, мВ (среднее за точку)"); axs[0].legend(fontsize=7)
        axs[1].set_xlabel("время усреднения τ, с"); axs[1].set_ylabel("девиация Аллана, мВ"); axs[1].grid(alpha=.3, which="both")
        axs[0].set_title("дрейф"); axs[1].set_title("стабильность (Аллан)")
        fig.tight_layout(); fig.savefig(os.path.join(figd, "drift.png"), dpi=110); plt.close(fig)

    # ---- ступеньки
    if meta.get("steps"):
        fig, ax = plt.subplots(figsize=(7, 4))
        R["steps"] = []
        lvl = {}
        for s in meta["steps"]:
            v = S[s["key"] + "_mv"]; lvl[(s["dac"], s["c1"])] = float(np.mean(v[-max(3, len(v) // 5):]))
        for s in meta["steps"]:
            d = S[s["key"] + "_d"]; v = S[s["key"] + "_mv"]
            vf, vtgt = lvl.get((s["dac"], s["c0"])), lvl[(s["dac"], s["c1"])]
            if vf is None:
                continue
            st = step_times(d, v, vf, vtgt)
            st.update(dstep_us=float(d[1] - d[0]) / 1e3 if len(d) > 1 else 0.5, dac=s["dac"], c0=s["c0"], c1=s["c1"], dV_mV=vtgt - vf, lsb_mV=(vtgt - vf) / (s["c1"] - s["c0"]),
                      read_ns=s.get("read_ns"), rise_10_90_us=(st["t90_us"] - st["t10_us"]) if st["t90_us"] is not None and st["t10_us"] is not None else None)
            R["steps"].append(st)
            ax.plot(d / 1e3, (v - vf) / (vtgt - vf), ".-", ms=3, label=f"ЦАП {s['dac']}: {s['c0']}→{s['c1']}")
        ax.axhline(1, color="k", lw=.5); ax.axhline(0.9, color="k", lw=.3, ls=":")
        ax.axvline(tau_us, color="r", lw=.8, ls="--", label=f"τ бита = {tau_us:g} мкс")
        ax.set_xlabel("задержка после записи в ЦАП, мкс (+ постоянная задержка выборки АЦП)"); ax.set_ylabel("доля ступеньки")
        ax.set_title("установление ЦАП"); ax.legend(fontsize=7); ax.grid(alpha=.3)
        fig.tight_layout(); fig.savefig(os.path.join(figd, "step.png"), dpi=110); plt.close(fig)

    R["verdict"] = verdict(R, meta, vt_of)
    json.dump(R, open(os.path.join(D, "results_dac.json"), "w"), indent=1, ensure_ascii=False)
    write_report(D, R, meta)
    return R


def verdict(R, meta, vt_of):
    """Пересчёт шума в единицы модели p-бита: P(1) = ½(1 + tanh((V0 − V)/V_T)), h = (V0 − V)/V_T, J = ΔV0/(2·V_T)."""
    code0 = str(meta["codes"][0])
    rc = R["codes"][code0]
    lsb = None
    if R.get("steps"):
        ls = [abs(s["lsb_mV"]) for s in R["steps"] if s.get("lsb_mV")]
        lsb = float(np.mean(ls)) if ls else None
    lsb = lsb or 12.9
    out = dict(lsb_dac_mV=lsb, per_dac={})
    for c, e in rc["dac"].items():
        vt = vt_of[PAD[c]]
        s = e["sigma_mV"]; up = e["upper_mV"]
        out["per_dac"][c] = dict(
            sigma_mV=s, upper_mV=up, method=e["method"],
            sigma_h=s / vt, upper_h=up / vt,                                 # случайное поле в единицах h
            dVT_rel=math.pi / 4 * (up / vt) ** 2,                            # уширение сигмоиды (верхняя граница)
            sigma_vs_lsb=up / lsb,
            J_step_per_code=lsb / (2 * vt))
    ab = next((p for p in rc["pairs"] if p["kind"] == "разные ЦАП" and {p["a"], p["b"]} == {PAD["A"], PAD["B"]}), None)
    if ab:
        va, vb = vt_of[PAD["A"]], vt_of[PAD["B"]]
        out["common"] = dict(cov_mV2=ab["cov_mV2"], se_mV2=ab["se_mV2"], corr_pins=ab["corr"],
                             rho_bits_pred=ab["cov_mV2"] / (va * vb), rho_bits_se=ab["se_mV2"] / (va * vb))
    if R.get("slow"):
        out["drift"] = [dict(pin=s["pin"], span_mV=s["span_mV"], span_h=s["span_mV"] / vt_of.get(s["pin"], R["vt_mV"]),
                             allan_10s_mV=s["allan_10s_mV"]) for s in R["slow"]]
    if R.get("steps"):
        t90 = [s["t90_us"] for s in R["steps"] if s["t90_us"] is not None]
        out["settle_t90_us"] = max(t90) if t90 else None
        # если уже первая точка выше 10 %, ЦАП успел почти установиться за время самого чтения АЦП
        fast = [s for s in R["steps"] if s["t10_us"] == 0.0 and s["t90_us"] is not None and s["t90_us"] <= R["steps"][0].get("dstep_us", 0.5)]
        rn = [s["read_ns"] for s in R["steps"] if s.get("read_ns")]
        out["settle_unresolved"] = len(fast) == len(R["steps"])
        out["read_us"] = max(rn) / 1e3 if rn else None
    return out


def make_checks(R):
    v = R["verdict"]
    res = []
    for c, d in v["per_dac"].items():
        r = d["upper_h"]
        res.append(Check(f"dac_noise_vs_VT[{c}]", r < 0.05, round(r, 4), 0.05,
                         f"σ_ЦАП ≤ {d['upper_mV']:.2f} мВ = {r:.3f}·V_T → сигмоида шире на ≤ {d['dVT_rel']:.2%}"))
        res.append(Check(f"dac_noise_vs_lsb[{c}]", d["sigma_vs_lsb"] < 0.5, round(d["sigma_vs_lsb"], 3), 0.5,
                         f"σ_ЦАП = {d['sigma_vs_lsb']:.2f} шага ЦАП ({v['lsb_dac_mV']:.1f} мВ): "
                         + ("точность поля ограничена шагом, а не шумом" if d["sigma_vs_lsb"] < 0.5 else "шум сравним с шагом")))
    if "common" in v:
        c = v["common"]; r = c["rho_bits_pred"]
        res.append(Check("dac_common_mode", abs(r) < 0.01, round(r, 5), 0.01,
                         f"общий шум A/B {c['cov_mV2']:+.3f}±{c['se_mV2']:.3f} мВ² → ρ битов ≈ {r:+.1e} "
                         f"(у пары 1 измерено −0.089)"))
    for d in v.get("drift", []):
        res.append(Check(f"dac_drift[GPIO{d['pin']}]", d["span_h"] < 0.05, round(d["span_h"], 4), 0.05,
                         f"размах за запись {d['span_mV']:.2f} мВ = {d['span_h']:.3f}·V_T"))
    if v.get("settle_unresolved"):
        tau = R["tau_us"]; ru = v.get("read_us")
        res.append(Check("dac_settle", None if ru is None or ru >= tau else True, ru, tau,
                         f"ЦАП устанавливается быстрее, чем длится чтение АЦП (~{ru or 0:.1f} мкс): точнее этим способом не измерить"))
    elif v.get("settle_t90_us") is not None:
        t = v["settle_t90_us"]; tau = R["tau_us"]
        res.append(Check("dac_settle", t < tau, round(t, 2), tau, f"ЦАП доходит до 90 % за {t:.1f} мкс (τ бита {tau:g} мкс)"))
    return res


def write_report(D, R, meta):
    v = R["verdict"]
    L = [f"# Шум ЦАП ESP32 — {meta['time']}", "",
         f"Прошивка `{meta['fw']}`, выводы {meta['pins']}, V_T = {R['vt_mV']:g} / {R['vt_b_mV']:g} мВ (A/B), τ = {R['tau_us']:g} мкс."
         + (f" Заметка: {meta['note']}" if meta.get("note") else ""), ""]
    for code, rc in R["codes"].items():
        L += [f"## Код {code} (ослабление {rc['atten_dB']} дБ, {rc['records']}×{rc['frames']} кадров, "
              f"fs = {rc['fs_Hz'] / 1e3:.1f} кГц, шаг АЦП {rc['adc_lsb_mV']:.2f} мВ)", "",
              "| канал | V, мВ | σ всего, мВ | <100 Гц | 0.1–1 кГц | >1 кГц | 50/100/150 Гц | размах 99.8 % |",
              "|---|---|---|---|---|---|---|---|"]
        for c in rc["channels"]:
            L.append(f"| {c['name']} | {c['mean_mV']:.0f} | {c['sigma_mV']:.2f} | {c['sigma_lt100Hz']:.2f} | "
                     f"{c['sigma_100_1k']:.2f} | {c['sigma_gt1k']:.2f} | {c['mains_mV']:.2f} | {c['p2p_mV']:.1f} |")
        if rc["pairs"]:
            L += ["", "| пара | что это | ковариация, мВ² | корреляция | в т.ч. <100 Гц |", "|---|---|---|---|---|"]
            for p in rc["pairs"]:
                L.append(f"| GPIO{p['a']}×GPIO{p['b']} | {p['kind']} | {p['cov_mV2']:+.3f} ± {p['se_mV2']:.3f} | "
                         f"{p['corr']:+.3f} | {p['cov_lt100Hz']:+.3f} |")
        L += ["", "| ЦАП | σ_ЦАП, мВ | как получено | шум самого АЦП, мВ |", "|---|---|---|---|"]
        for c, e in rc["dac"].items():
            L.append(f"| {c} | {e['sigma_mV']:.2f} (≤ {e['upper_mV']:.2f}) | {e['method']} | "
                     + (f"{e['adc_only_mV']:.2f}" if e["adc_only_mV"] is not None else "—") + " |")
        L.append("")
    L += ["![спектр](fig/psd.png)", ""]
    if R.get("slow"):
        L += ["## Дрейф", "", "| вывод | длительность, с | размах, мВ | наклон, мВ/мин | Аллан 10 с, мВ |", "|---|---|---|---|---|"]
        for s in R["slow"]:
            L.append(f"| GPIO{s['pin']} | {s['duration_s']:.0f} | {s['span_mV']:.2f} | {s['slope_mV_min']:+.3f} | "
                     + (f"{s['allan_10s_mV']:.3f}" if s["allan_10s_mV"] is not None else "—") + " |")
        L += ["", "![дрейф](fig/drift.png)", ""]
    if R.get("steps"):
        L += ["## Установление после записи в ЦАП", "",
              "| ЦАП | ступенька | ΔV, мВ | мВ/код | t10, мкс | t50, мкс | t90, мкс | 10→90 %, мкс | выброс |", "|---|---|---|---|---|---|---|---|---|"]
        f = lambda x: "—" if x is None else f"{x:.2f}"
        for s in R["steps"]:
            L.append(f"| {s['dac']} | {s['c0']}→{s['c1']} | {s['dV_mV']:+.1f} | {s['lsb_mV']:.2f} | {f(s['t10_us'])} | "
                     f"{f(s['t50_us'])} | {f(s['t90_us'])} | {f(s['rise_10_90_us'])} | {s['overshoot']:.0%} |")
        L += ["", "Время отсчитано от записи в ЦАП до начала чтения АЦП; момент выборки внутри чтения добавляет "
              "постоянную задержку, поэтому надёжнее всего время 10→90 %.", "", "![ступенька](fig/step.png)", ""]
    L += ["## Что это значит для p-бита", "",
          "Модель: P(1) = ½(1 + tanh((V0 − V)/V_T)), поле h = (V0 − V)/V_T, вес J = ΔV0/(2·V_T).", ""]
    for c, d in v["per_dac"].items():
        L += [f"- **ЦАП {c}:** σ = {d['sigma_mV']:.2f} мВ (не больше {d['upper_mV']:.2f}) → случайное поле σ_h ≤ {d['upper_h']:.4f}, "
              f"сигмоида шире на ≤ {d['dVT_rel']:.3%}. Один шаг ЦАП ({v['lsb_dac_mV']:.1f} мВ) = Δh {v['lsb_dac_mV'] / R['vt_mV']:.3f} "
              f"= ΔJ {d['J_step_per_code']:.3f}; шум = {d['sigma_vs_lsb']:.2f} шага."]
    if "common" in v:
        c = v["common"]
        L.append(f"- **Общий шум A и B:** {c['cov_mV2']:+.3f} ± {c['se_mV2']:.3f} мВ² → корреляция битов от него ρ ≈ "
                 f"{c['rho_bits_pred']:+.1e} ± {c['rho_bits_se']:.1e}. Измеренная паразитная ρ = −0.089: "
                 + ("ЦАП её не объясняет." if abs(c["rho_bits_pred"]) < 0.02 else "ЦАП может давать заметную часть, проверить."))
    for d in v.get("drift", []):
        L.append(f"- **Дрейф GPIO{d['pin']}:** размах {d['span_mV']:.2f} мВ = {d['span_h']:.3f} в единицах h.")
    if v.get("settle_t90_us") is not None:
        L.append(f"- **Установление:** до 90 % за ≤ {v['settle_t90_us']:.1f} мкс при τ бита {R['tau_us']:g} мкс.")
    L += ["", "## Проверки", ""] + [f"- {c}" for c in make_checks(R)]
    open(os.path.join(D, "report.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")


# ================================================================== main
def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", help="порт ESP32 (по умолчанию первый /dev/ttyUSB*)")
    ap.add_argument("--sim", action="store_true", help="имитатор вместо ESP32")
    ap.add_argument("--analyze", metavar="ПАПКА", help="только пересчитать анализ готовой папки")
    ap.add_argument("--dacs", default="AB", help="какие ЦАП мерить: A, B или AB (по умолчанию AB)")
    ap.add_argument("--cross", type=int, default=None, metavar="GPIO",
                    help="второй АЦП на том же узле: провод от GPIO25 к этому выводу АЦП1 (36 или 39)")
    ap.add_argument("--codes", type=int, nargs="+", default=[124], help="коды ЦАП (по умолчанию 124 ≈ V0 пары 1)")
    ap.add_argument("--atten", default="auto", choices=["auto", "6", "12"], help="ослабление АЦП, дБ")
    ap.add_argument("--N", type=int, default=0, help="кадров в записи (0 = сколько влезет в память ESP32)")
    ap.add_argument("--records", type=int, default=8, help="записей на код")
    ap.add_argument("--dt-us", type=int, default=50, help="шаг кадра, мкс (fs = 1/dt)")
    ap.add_argument("--slow-s", type=float, default=60, help="длительность записи дрейфа, с (0 = не мерить)")
    ap.add_argument("--slow-n", type=int, default=2000, help="кадров в одной точке дрейфа")
    ap.add_argument("--no-step", dest="step", action="store_false", help="не мерить установление")
    ap.add_argument("--step-codes", type=int, default=8, help="высота ступеньки, кодов")
    ap.add_argument("--step-tmax-ns", type=int, default=40000)
    ap.add_argument("--step-dt-ns", type=int, default=500)
    ap.add_argument("--step-reps", type=int, default=32)
    ap.add_argument("--vt", type=float, default=89.0, help="V_T бита A, мВ (пара 1: 89)")
    ap.add_argument("--vt-b", type=float, default=79.0, help="V_T бита B, мВ (пара 1: 79)")
    ap.add_argument("--tau-us", type=float, default=10.0, help="время корреляции бита, мкс")
    ap.add_argument("--note", default="", help="заметка в отчёт (что подключено к выводам)")
    a = ap.parse_args()
    a.dacs = [c for c in a.dacs.upper() if c in "AB"]
    if a.cross is not None and a.cross not in ADC1_PINS - {34, 35}:
        sys.exit("--cross: нужен свободный вывод АЦП1, например 36 или 39 (34/35 заняты выходами битов)")
    if a.cross and "A" not in a.dacs:
        sys.exit("--cross меряет ЦАП A: оставьте A в --dacs")

    with experiment("dac_noise") as ex:
        if a.analyze:
            D = ex.set_dir(a.analyze)
        else:
            sub = time.strftime("%Y-%m-%d_%H%M") + ("_sim" if a.sim else "")
            D = ex.set_dir(os.path.join(DATA, "tmp" if a.sim else "analysis", "dac_noise", sub))
            dev = FakeNoiseBench() if a.sim else NoiseBench(find_port(a.port))
            measure(dev, a, ex, D)
        R = analyze(D, ex, vt=a.vt if a.analyze else None, vt_b=a.vt_b if a.analyze else None,
                    tau_us=a.tau_us if a.analyze else None)
        v = R["verdict"]
        for c, d in v["per_dac"].items():
            ex.log(f"ЦАП {c}: σ = {d['sigma_mV']:.2f} мВ (≤ {d['upper_mV']:.2f}) = {d['upper_h']:.4f}·V_T; {d['method']}")
            ex.result(**{f"sigma_{c}_mV": round(d["sigma_mV"], 3), f"sigma_{c}_h": round(d["upper_h"], 4)})
        if "common" in v:
            ex.log(f"общий шум A/B: {v['common']['cov_mV2']:+.3f} мВ² → ρ битов ≈ {v['common']['rho_bits_pred']:+.1e}")
            ex.result(rho_common=round(v["common"]["rho_bits_pred"], 5))
        if v.get("settle_t90_us") is not None:
            ex.log(f"установление до 90 %: {v['settle_t90_us']:.1f} мкс")
            ex.result(t90_us=round(v["settle_t90_us"], 2))
        res = make_checks(R)
        report(res, log=ex.log)
        ex.add_checks(res)
        ex.log(f"отчёт: {rel(os.path.join(D, 'report.md'))}")


if __name__ == "__main__":
    main()
