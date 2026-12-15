#!/usr/bin/env python3
"""Одна точка входа для измерения p-битов. Подробно: README.md, раздел «Измерения».

  python3 src/pbit.py check                      есть ли связь и живы ли биты (5 с)
  python3 src/pbit.py measure 3 7                бит №3 на канале A, №7 на B; полный съём, без сохранения
  python3 src/pbit.py measure 3 7 --save         то же + сохранить прогон и добавить в общий реестр
  python3 src/pbit.py measure 3 - --quick        один бит на канале A, быстрый съём (~1 мин)
  python3 src/pbit.py list                       общий реестр всех сохранённых измерений
  python3 src/pbit.py list --bit 3               история одного бита
  python3 src/pbit.py analyze <папка> [--save]   пересчитать прогон (и при --save занести в реестр)
  python3 src/pbit.py register <папка> 3 7       занести старый прогон в реестр под номерами битов

Пара, связанная резистором (docs/coupling_plan.md):
  python3 src/pbit.py couple 3 7 --R 100k --Rs 10k --dir AB --vswing 3500 --save
                                                 выход A → R → порог B; съём ~4 мин (--quick ~1.5 мин)
  python3 src/pbit.py couple 3 7 --R inf --save  та же пара без резистора: паразитный фон J_par
  python3 src/pbit.py couple-analyze <папка>     пересчитать один прогон связи
  python3 src/pbit.py couple-summary [--bits 3 7] сводка J(R) по всем сохранённым прогонам связи
  python3 src/pbit.py couple 3 7 --R 100k --sim  проверка программы на имитаторе, без ESP32
"""
import argparse, csv, glob, json, os, shutil, sys, time

_missing = []
for _m, _pkg in (("numpy", "numpy"), ("scipy", "scipy"), ("matplotlib", "matplotlib"), ("serial", "pyserial")):
    try:
        __import__(_m)
    except ImportError:
        _missing.append(_pkg)
if _missing:
    sys.exit(f"Не хватает пакетов: {' '.join(_missing)} (python: {sys.executable}).\n"
             "Установите их одной командой из корня проекта:\n"
             "  python3 -m pip install -r requirements.txt\n"
             "или на Ubuntu без pip: sudo apt install python3-serial python3-numpy python3-scipy python3-matplotlib\n"
             "Подробно: README.md, раздел «Установка».")
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
RUNS = os.path.join(DATA, "runs")
TMP = os.path.join(DATA, "tmp")
REGISTRY = os.path.join(DATA, "registry.csv")
COUPLING_RUNS = os.path.join(DATA, "coupling")
COUPLING_REGISTRY = os.path.join(DATA, "coupling.csv")
sys.path.insert(0, HERE)

FIELDS = ["run", "date", "mode", "bit", "channel", "partner",
          "V0_mV", "VT_mV", "VT_low_side_mV", "VT_high_side_mV", "asym",
          "tau_us", "flips_per_s", "drift_span_mV", "rho_partner", "rho_sigma", "coh_below_1kHz", "note", "path"]


def bit_arg(x):
    return None if x in ("-", "none", "") else str(x)


def find_port(p):
    if p:
        return p
    ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    if not ports:
        sys.exit("ESP32 не найдена: нет /dev/ttyUSB* и /dev/ttyACM*")
    return ports[0]


def open_bench(port):
    import serial
    from bench_measure import Bench
    port = find_port(port)
    try:
        return Bench(port)
    except serial.SerialException as e:
        sys.exit(f"Порт {port} занят или недоступен ({e}).\n"
                 f"Закройте монитор PlatformIO / другой терминал на этом порту. Кто держит порт: fuser -v {port}")
    except RuntimeError:
        sys.exit(f"На {port} не отвечает прошивка стенда. Залейте её: cd fromesp/bench && pio run -t upload")


def run_name(bits):
    nm = lambda b: b if b is not None else "none"
    return time.strftime("%Y-%m-%d_%H%M") + f"_A{nm(bits[0])}_B{nm(bits[1])}"


# ---------------------------------------------------------------- сводка
def summarize(D):
    """Строки реестра (по одной на подключённый бит) из папки прогона с готовым results.json."""
    R = json.load(open(os.path.join(D, "results.json")))
    meta = json.load(open(os.path.join(D, "meta.json")))
    bits = {"A": meta.get("bit_A"), "B": meta.get("bit_B")}
    caps = [c for c in R.get("captures", []) if c["name"].startswith("cap_dt")]
    xc = [c for c in caps if c["name"].startswith(("cap_dt1000_", "cap_dt10000_"))] or caps
    both = all(v is not None for v in bits.values())
    coh = [v for k, v in R.get("coherence", {}).items() if k.endswith(":0-1000Hz")]
    rows = []
    stuck = R.get("stuck", {})
    both = both and not stuck
    for lab in "AB":
        if bits[lab] is not None and lab in stuck:
            other = "B" if lab == "A" else "A"
            rows.append({"run": os.path.basename(os.path.normpath(D)), "date": meta.get("date", ""), "mode": meta.get("mode", ""),
                         "bit": bits[lab], "channel": lab, "partner": bits[other] or "",
                         "note": f"НЕ ПЕРЕКЛЮЧАЕТСЯ: на всей шкале ЦАП выход = {stuck[lab]['state']}"
                                 + (f"; {meta['note']}" if meta.get("note") else ""),
                         "path": os.path.relpath(D, ROOT)})
            continue
        if bits[lab] is None or lab not in R.get("sigmoid", {}):
            continue
        s = R["sigmoid"][lab]
        lo, hi = s["lin"]["P>0.5"]["VT_mV"], s["lin"]["P<0.5"]["VT_mV"]
        dr = R.get("drift", {}).get(lab)
        other = "B" if lab == "A" else "A"
        rows.append({
            "run": os.path.basename(os.path.normpath(D)), "date": meta.get("date", ""), "mode": meta.get("mode", ""),
            "bit": bits[lab], "channel": lab, "partner": bits[other] or "",
            "V0_mV": f"{s['V0_mV']:.1f}", "VT_mV": f"{s['VT_mV']:.1f}",
            "VT_low_side_mV": f"{lo:.1f}", "VT_high_side_mV": f"{hi:.1f}", "asym": f"{lo / hi:.2f}",
            "tau_us": f"{np.median([c[lab]['tau_int_us'] for c in caps]):.2f}" if caps else "",
            "flips_per_s": f"{np.median([c[lab]['pcnt_per_s'] for c in caps]):.0f}" if caps else "",
            "drift_span_mV": f"{dr['span_code'] * R['mv_per_code']:.2f}" if dr else "",
            "rho_partner": f"{np.mean([c['xcorr0'] for c in xc]):+.3f}" if both and xc else "",
            "rho_sigma": f"{np.mean([c['xcorr_sigma'] for c in xc]) / np.sqrt(len(xc)):.3f}" if both and xc else "",
            "coh_below_1kHz": f"{np.mean(coh):+.2f}" if both and coh else "",
            "note": meta.get("note", ""), "path": os.path.relpath(D, ROOT),
        })
    return rows


def print_rows(rows, cols=("run", "bit", "channel", "partner", "V0_mV", "VT_mV", "asym", "tau_us",
                           "flips_per_s", "drift_span_mV", "rho_partner", "rho_sigma", "note")):
    if not rows:
        print("(пусто)"); return
    w = {c: max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in cols}
    print("  ".join(c.ljust(w[c]) for c in cols))
    for r in rows:
        print("  ".join(str(r.get(c, "")).ljust(w[c]) for c in cols))


def write_report(D, rows):
    R = json.load(open(os.path.join(D, "results.json")))
    meta = json.load(open(os.path.join(D, "meta.json")))
    L = [f"# Прогон {os.path.basename(os.path.normpath(D))}", "",
         f"Биты: A = {meta.get('bit_A') or '—'}, B = {meta.get('bit_B') or '—'}. Режим: {meta.get('mode')}. "
         f"Дата: {meta.get('date')}. {meta.get('note', '')}", "",
         "| бит | канал | V₀, мВ | V_T, мВ | V_T слева / справа, мВ | τ, мкс | переключений/с | дрейф V₀, мВ | ρ с соседом |",
         "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if "V0_mV" not in r:
            L.append(f"| {r['bit']} | {r['channel']} | {r['note']} ||||||| ")
            continue
        L.append(f"| {r['bit']} | {r['channel']} | {r['V0_mV']} | {r['VT_mV']} | {r['VT_low_side_mV']} / {r['VT_high_side_mV']} | "
                 f"{r['tau_us']} | {r['flips_per_s']} | {r['drift_span_mV'] or '—'} | {r['rho_partner'] or '—'} {('± ' + r['rho_sigma']) if r['rho_sigma'] else ''} |")
    L += ["", "V₀ и V_T — по прямой atanh(1−2P) на 0.05<P<0.95 в калиброванных мВ на выводе ЦАП. "
          "«Слева / справа» — наклоны по половинам P>0.5 и P<0.5 (у идеального tanh совпадают). "
          "ρ — одновременная корреляция выходов у V₀ (у независимых битов 0 ± σ).", ""]
    figs = ["sweep_coarse", "sigmoid", "rate_corr_vs_bias", "autocorr", "dwell", "xcorr", "coherence", "sampling_pcnt", "xtalk", "drift"]
    if R.get("stuck"):
        L += [f"Канал {k} не переключается на всей шкале ЦАП (выход всё время {v['state']}): он исключён из сигмоиды, "
              "дрейфа и парных величин (ρ, когерентность, наводка). Смотрите график sweep_coarse." for k, v in R["stuck"].items()] + [""]
        figs = [f for f in figs if f not in ("xcorr", "rate_corr_vs_bias")]
    for f in figs:
        if os.path.exists(os.path.join(D, "fig", f + ".png")):
            L.append(f"![{f}](fig/{f}.png)")
    open(os.path.join(D, "report.md"), "w").write("\n".join(L) + "\n")


# ---------------------------------------------------------------- реестр
def read_registry():
    if not os.path.exists(REGISTRY):
        return []
    with open(REGISTRY, newline="") as f:
        return list(csv.DictReader(f))


def register(rows):
    os.makedirs(DATA, exist_ok=True)
    runs = {r["run"] for r in rows}
    old = [r for r in read_registry() if r["run"] not in runs]   # повторная запись прогона заменяет старую
    with open(REGISTRY, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in old + rows:
            w.writerow(r)
    print(f"Добавлено в реестр {os.path.relpath(REGISTRY, ROOT)}: {len(rows)} строк(и)")


def finish(D, save):
    from bench_analyze import analyze
    import warnings
    warnings.filterwarnings("ignore")
    print("анализ...", flush=True)
    analyze(D)
    rows = summarize(D)
    write_report(D, rows)
    print()
    print_rows(rows)
    print(f"\nОтчёт: {os.path.relpath(os.path.join(D, 'report.md'), ROOT)}, графики: {os.path.relpath(os.path.join(D, 'fig'), ROOT)}/")
    if save:
        register(rows)
    else:
        print("Не сохранено (нет --save): папка data/tmp перезапишется при следующем пробном запуске.")


# ---------------------------------------------------------------- команды
def cmd_check(a):
    b = open_bench(a.port)
    print("Прошивка отвечает. Доля единиц на выходах при разных кодах ЦАП:")
    print(" код    A      B")
    for c in [0, 64, 96, 112, 120, 128, 136, 144, 160, 192, 255]:
        b.set(c, c, 0.03)
        m = b.meas(50000, 1000)
        print(f" {c:3d}  {m['n1'] / m['N']:.3f}  {m['n2'] / m['N']:.3f}")
    print("Живой бит проходит от ~1.000 к ~0.000. Если канал всё время 0 или 1, бит не подключён или не запитан.")


def cmd_measure(a):
    bits = (bit_arg(a.bitA), bit_arg(a.bitB))
    if bits == (None, None):
        sys.exit("Укажите хотя бы один бит")
    name = run_name(bits)
    if a.save:
        D = os.path.join(RUNS, name)
        if os.path.exists(D):
            sys.exit(f"{D} уже есть")
    else:
        shutil.rmtree(TMP, ignore_errors=True)
        D = os.path.join(TMP, name)
    b = open_bench(a.port)
    from bench_measure import measure
    t0 = time.time()
    print(f"{'Сохраняемый' if a.save else 'Пробный'} прогон, режим {'quick (~1 мин)' if a.quick else 'full (~13 мин)'}: {os.path.relpath(D, ROOT)}")
    measure(b, D, "quick" if a.quick else "full", bits, a.drift_min,
            log=lambda s: print(f"[{time.time() - t0:5.0f} с] {s}", flush=True))
    if a.note:
        m = json.load(open(os.path.join(D, "meta.json"))); m["note"] = a.note
        json.dump(m, open(os.path.join(D, "meta.json"), "w"), indent=1)
    finish(D, a.save)


def cmd_analyze(a):
    D = os.path.abspath(a.dir)
    if a.save and not D.startswith(RUNS):
        print("Внимание: регистрирую папку вне data/runs — не удаляйте её.")
    finish(D, a.save)


def cmd_register(a):
    D = os.path.abspath(a.dir)
    m = json.load(open(os.path.join(D, "meta.json")))
    m["bit_A"], m["bit_B"] = bit_arg(a.bitA), bit_arg(a.bitB)
    if a.note:
        m["note"] = a.note
    m.setdefault("date", time.strftime("%Y-%m-%d %H:%M", time.localtime(m.get("t_start", time.time()))))
    m.setdefault("mode", "full")
    json.dump(m, open(os.path.join(D, "meta.json"), "w"), indent=1)
    finish(D, True)


def cmd_list(a):
    rows = read_registry()
    if a.bit:
        rows = [r for r in rows if r["bit"] == a.bit]
    print_rows(rows)
    if a.bit and len(rows) > 1:
        for k in ("V0_mV", "VT_mV", "tau_us"):
            v = np.array([float(r[k]) for r in rows if r[k]])
            print(f"{k}: среднее {v.mean():.2f}, разброс между прогонами {v.std():.2f}")


# ---------------------------------------------------------------- связь через резистор
def coupling_finish(D, save):
    import coupling, warnings
    warnings.filterwarnings("ignore")
    print("анализ...", flush=True)
    coupling.analyze_pair(D)
    row = coupling.summary_row(D, ROOT)
    print()
    print_rows([row], cols=("run", "R_c", "dir", "J_clamp_BA", "J_theory_BA", "J_clamp_AB", "J_theory_AB",
                            "J_eff", "dJ_eff", "J_inst", "eta", "xc_peak_lag_us"))
    print(f"\nОтчёт: {os.path.relpath(os.path.join(D, 'report.md'), ROOT)}")
    if save:
        old = []
        if os.path.exists(COUPLING_REGISTRY):
            with open(COUPLING_REGISTRY, newline="") as f:
                old = [r for r in csv.DictReader(f) if r["run"] != row["run"]]
        with open(COUPLING_REGISTRY, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=coupling.SUMMARY_FIELDS, extrasaction="ignore")
            w.writeheader()
            for r in old + [row]:
                w.writerow(r)
        print(f"Добавлено в {os.path.relpath(COUPLING_REGISTRY, ROOT)}")


def cmd_couple(a):
    import coupling
    Rc = coupling.parse_ohm(a.R)
    Rs = coupling.parse_ohm(a.Rs) if a.Rs else None
    name = time.strftime("%Y-%m-%d_%H%M") + f"_A{a.bitA}_B{a.bitB}_R{coupling.fmt_ohm(Rc)}_{a.dir}" + ("_sim" if a.sim else "")
    if a.save and not a.sim:
        D = os.path.join(COUPLING_RUNS, name)
        if os.path.exists(D):
            sys.exit(f"{D} уже есть")
    else:
        D = os.path.join(TMP, "coupling", name)
        shutil.rmtree(D, ignore_errors=True)
    if a.sim:
        b = coupling.FakeBench(Rc, R_s=Rs or 10e3, direction=a.dir, vswing=a.vswing or 3500.0,
                               J_par=a.sim_jpar, eta=a.sim_eta)
    else:
        b = open_bench(a.port)
    meta = dict(bit_A=a.bitA, bit_B=a.bitB, R_c=Rc, R_s=Rs, dir=a.dir, vswing_mV=a.vswing, note=a.note,
                grid=False if a.no_grid else None, sim=a.sim,
                wiring=f"dir={a.dir}: выход источника → R_c → узел порога мишени; ЦАП мишени → R_s → тот же узел")
    t0 = time.time()
    print(f"Связь через R_c = {coupling.fmt_ohm(Rc)}, направление {a.dir}, режим {'quick' if a.quick else 'full'}: "
          f"{os.path.relpath(D, ROOT)}")
    coupling.measure_pair(b, D, "quick" if a.quick else "full", meta,
                          log=lambda s: print(f"[{time.time() - t0:5.0f} с] {s}", flush=True))
    coupling_finish(D, a.save and not a.sim)


def cmd_couple_analyze(a):
    coupling_finish(os.path.abspath(a.dir), a.save)


def cmd_couple_summary(a):
    import coupling
    roots = [COUPLING_RUNS] if not a.dir else [os.path.abspath(a.dir)]
    dirs = sorted(d for r in roots for d in glob.glob(os.path.join(r, "*")) if os.path.exists(os.path.join(d, "results.json")))
    if a.bits:
        dirs = [d for d in dirs if (json.load(open(os.path.join(d, "meta.json"))).get("bit_A"),
                                    json.load(open(os.path.join(d, "meta.json"))).get("bit_B")) == tuple(a.bits)]
    if not dirs:
        sys.exit("Нет прогонов связи с results.json")
    out = os.path.abspath(a.dir) if a.dir else COUPLING_RUNS
    res = coupling.summarize_runs(dirs, os.path.join(out, "summary_J_vs_R.png"), os.path.join(out, "summary.md"))
    print_rows([coupling.summary_row(d, ROOT) for d in dirs],
               cols=("run", "R_c", "dir", "J_clamp_BA", "J_theory_BA", "J_clamp_AB", "J_eff", "dJ_eff", "J_inst", "eta"))
    for tgt, r in (res or {}).items():
        print(f"мишень {tgt}: ΔV0 = ({r['slope_mV_kOhm']:+.0f} ± {r['dslope']:.0f}) мВ·кОм / R_c {r['offset_mV']:+.1f} мВ"
              + (f", R_s' = {r['Rs_eff_kOhm']:.2f} кОм" if r.get("Rs_eff_kOhm") else ""))
    print(f"Сводка: {os.path.relpath(os.path.join(out, 'summary.md'), ROOT)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=None, help="по умолчанию первый /dev/ttyUSB* или /dev/ttyACM*")
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("check"); p.set_defaults(f=cmd_check)
    p = sp.add_parser("measure")
    p.add_argument("bitA", help="номер бита на канале A (GPIO25→вход, выход→GPIO34); '-' если пусто")
    p.add_argument("bitB", help="номер бита на канале B (GPIO26→вход, выход→GPIO35); '-' если пусто")
    p.add_argument("--save", action="store_true", help="сохранить в data/runs и добавить в общий реестр")
    p.add_argument("--quick", action="store_true", help="быстрый съём ~1 мин (без наводок, дрейфа, фильтра PCNT)")
    p.add_argument("--note", default="", help="комментарий в реестр, например 'после замены резистора'")
    p.add_argument("--drift-min", type=float, default=None, help="длительность записи дрейфа, мин (full: 5)")
    p.set_defaults(f=cmd_measure)
    p = sp.add_parser("analyze"); p.add_argument("dir"); p.add_argument("--save", action="store_true"); p.set_defaults(f=cmd_analyze)
    p = sp.add_parser("register"); p.add_argument("dir"); p.add_argument("bitA"); p.add_argument("bitB")
    p.add_argument("--note", default=""); p.set_defaults(f=cmd_register)
    p = sp.add_parser("list"); p.add_argument("--bit", default=None); p.set_defaults(f=cmd_list)
    p = sp.add_parser("couple", help="пара, связанная резистором (docs/coupling_plan.md)")
    p.add_argument("bitA"); p.add_argument("bitB")
    p.add_argument("--R", required=True, help="резистор связи R_c: 100k, 1M, 47000; inf — без резистора (фон)")
    p.add_argument("--Rs", default="10k", help="резистор между ЦАП и узлом порога мишени (по умолчанию 10k; 0 — нет)")
    p.add_argument("--dir", default="AB", choices=["AB", "BA", "both"],
                   help="AB: выход A → R → порог B; BA: наоборот; both: два резистора, связь в обе стороны")
    p.add_argument("--vswing", type=float, default=None, help="размах выхода источника V_OH − V_OL, мВ (мультиметром)")
    p.add_argument("--save", action="store_true", help="сохранить в data/coupling и в реестр data/coupling.csv")
    p.add_argument("--quick", action="store_true", help="быстрый съём ~1.5 мин без сетки смещений")
    p.add_argument("--no-grid", action="store_true", help="полный съём, но без сетки 5×5")
    p.add_argument("--note", default="")
    p.add_argument("--sim", action="store_true", help="имитатор вместо ESP32 (проверка программы)")
    p.add_argument("--sim-jpar", type=float, default=-0.09, help="паразитный J в имитаторе")
    p.add_argument("--sim-eta", type=float, default=0.6, help="доля веса, доживающая до свободной динамики, в имитаторе")
    p.set_defaults(f=cmd_couple)
    p = sp.add_parser("couple-analyze"); p.add_argument("dir"); p.add_argument("--save", action="store_true")
    p.set_defaults(f=cmd_couple_analyze)
    p = sp.add_parser("couple-summary"); p.add_argument("--dir", default=None, help="папка с прогонами (по умолчанию data/coupling)")
    p.add_argument("--bits", nargs=2, default=None); p.set_defaults(f=cmd_couple_summary)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
