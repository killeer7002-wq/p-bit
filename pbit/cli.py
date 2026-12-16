"""Команды проекта. Запуск из корня проекта: python3 -m pbit <команда> …  Подробно: README.md.

Измерение одиночных битов (прошивка firmware, окружение bench):
  python3 -m pbit check                      есть ли связь и живы ли биты (5 с)
  python3 -m pbit measure 3 7                бит №3 на канале A, №7 на B; полный съём, без сохранения
  python3 -m pbit measure 3 7 --save         то же + сохранить прогон и добавить в общий реестр
  python3 -m pbit measure 3 - --quick        один бит на канале A, быстрый съём (~1 мин)
  python3 -m pbit list [--bit 3]             общий реестр / история одного бита
  python3 -m pbit analyze <папка> [--save]   пересчитать прогон (и при --save занести в реестр)
  python3 -m pbit register <папка> 3 7       занести старый прогон в реестр под номерами битов

Пара, связанная резистором (docs/plans/coupling_plan.md):
  python3 -m pbit couple 1 2 --R 100k --dir AB --vswing 3500 --save   (схема two_pbits: A=PBI2 бит 1, B=PBI1 бит 2)
  python3 -m pbit couple 3 7 --R inf --save  та же пара без резистора: паразитный фон J_par
  python3 -m pbit couple-analyze <папка>     пересчитать один прогон связи
  python3 -m pbit couple-summary [--bits 3 7] сводка J(R) по всем сохранённым прогонам связи
  python3 -m pbit couple 3 7 --R 100k --sim  проверка программы на имитаторе, без ESP32

Журнал и свои скрипты:
  python3 -m pbit journal [-n 20] [--bit 3] [--cmd measure]   что запускали и чем кончилось
  python3 -m pbit run                        список скриптов в scripts/
  python3 -m pbit run <скрипт> [аргументы]   запустить scripts/<скрипт>.py
"""
import argparse, glob, json, os, runpy, shutil, sys, time

import numpy as np

from pbit import checks, registry
from pbit.log import experiment, read_journal
from pbit.paths import ROOT, RUNS, TMP, COUPLING_RUNS, SCRIPTS, rel


def bit_arg(x):
    return None if x in ("-", "none", "") else str(x)


def run_name(bits):
    nm = lambda b: b if b is not None else "none"
    return time.strftime("%Y-%m-%d_%H%M") + f"_A{nm(bits[0])}_B{nm(bits[1])}"


def connect(a, ex):
    from pbit.hw.bench import open_bench
    b = open_bench(a.port)
    b.fw_version = ex.fw = b.version()
    return b


# ---------------------------------------------------------------- одиночные биты
def finish(D, save, ex):
    from pbit.analysis.single import analyze
    m = json.load(open(os.path.join(D, "meta.json")))
    ex.bits = ex.bits or (m.get("bit_A"), m.get("bit_B"))
    import warnings
    warnings.filterwarnings("ignore")
    print("анализ...", flush=True)
    analyze(D)
    rows = registry.summarize(D)
    registry.write_report(D, rows)
    print()
    registry.print_rows(rows)
    res = checks.for_single_run(rows)
    print()
    checks.report(res)
    checks.save(res, D)
    ex.add_checks(res)
    for r in rows:
        if "V0_mV" in r:
            ex.result(**{f"{r['channel']}{r['bit']}": f"V0 {r['V0_mV']} VT {r['VT_mV']} tau {r['tau_us']}"})
    if rows and rows[0].get("rho_partner"):
        ex.result(rho=f"{rows[0]['rho_partner']}±{rows[0]['rho_sigma']}")
    print(f"\nОтчёт: {rel(os.path.join(D, 'report.md'))}, графики: {rel(os.path.join(D, 'fig'))}/")
    if save:
        registry.register(rows)
    else:
        print("Не сохранено (нет --save): папка data/tmp перезапишется при следующем пробном запуске.")


def cmd_check(a, ex):
    b = connect(a, ex)
    print(f"Прошивка отвечает ({ex.fw}). Доля единиц на выходах при разных кодах ЦАП:")
    print(" код    A      B")
    pa, pb = [], []
    for c in [0, 64, 96, 112, 120, 128, 136, 144, 160, 192, 255]:
        b.set(c, c, 0.03)
        m = b.meas(50000, 1000)
        pa.append(m["n1"] / m["N"]); pb.append(m["n2"] / m["N"])
        print(f" {c:3d}  {pa[-1]:.3f}  {pb[-1]:.3f}")
    print("Живой бит проходит от ~1.000 к ~0.000. Если канал всё время 0 или 1, бит не подключён или не запитан.")
    res = [checks.bit_switches(pa, "A"), checks.bit_switches(pb, "B")]
    checks.report(res)
    ex.add_checks(res)


def cmd_measure(a, ex):
    bits = (bit_arg(a.bitA), bit_arg(a.bitB))
    if bits == (None, None):
        sys.exit("Укажите хотя бы один бит")
    ex.bits = bits
    name = run_name(bits)
    if a.save:
        D = os.path.join(RUNS, name)
        if os.path.exists(D):
            sys.exit(f"{D} уже есть")
    else:
        shutil.rmtree(TMP, ignore_errors=True)
        D = os.path.join(TMP, name)
    b = connect(a, ex)
    ex.set_dir(D)
    from pbit.measure.single import measure
    print(f"{'Сохраняемый' if a.save else 'Пробный'} прогон, режим {'quick (~1 мин)' if a.quick else 'full (~13 мин)'}: {rel(D)}")
    measure(b, D, "quick" if a.quick else "full", bits, a.drift_min, log=ex.log)
    if a.note:
        m = json.load(open(os.path.join(D, "meta.json"))); m["note"] = a.note
        json.dump(m, open(os.path.join(D, "meta.json"), "w"), indent=1)
    finish(D, a.save, ex)


def cmd_analyze(a, ex):
    D = ex.set_dir(a.dir)
    if a.save and not D.startswith(RUNS):
        print("Внимание: регистрирую папку вне data/runs — не удаляйте её.")
    finish(D, a.save, ex)


def cmd_register(a, ex):
    D = ex.set_dir(a.dir)
    m = json.load(open(os.path.join(D, "meta.json")))
    m["bit_A"], m["bit_B"] = bit_arg(a.bitA), bit_arg(a.bitB)
    ex.bits = (m["bit_A"], m["bit_B"])
    if a.note:
        m["note"] = a.note
    m.setdefault("date", time.strftime("%Y-%m-%d %H:%M", time.localtime(m.get("t_start", time.time()))))
    m.setdefault("mode", "full")
    json.dump(m, open(os.path.join(D, "meta.json"), "w"), indent=1)
    finish(D, True, ex)


def cmd_list(a, ex):
    rows = registry.read_registry()
    if a.bit:
        rows = [r for r in rows if r["bit"] == a.bit]
    registry.print_rows(rows)
    if a.bit and len(rows) > 1:
        for k in ("V0_mV", "VT_mV", "tau_us"):
            v = np.array([float(r[k]) for r in rows if r[k]])
            print(f"{k}: среднее {v.mean():.2f}, разброс между прогонами {v.std():.2f}")


# ---------------------------------------------------------------- связь через резистор
def coupling_finish(D, save, ex):
    from pbit.analysis import coupling
    import warnings
    warnings.filterwarnings("ignore")
    print("анализ...", flush=True)
    coupling.analyze_pair(D)
    row = coupling.summary_row(D, ROOT)
    print()
    registry.print_rows([row], cols=("run", "R_c", "dir", "J_clamp_BA", "J_theory_BA", "J_clamp_AB", "J_theory_AB",
                                     "J_eff", "dJ_eff", "J_inst", "eta", "xc_peak_lag_us",
                                     "J_eff_lag", "dJ_eff_lag", "J_lag_gain", "dJ_lag_gain"))
    res = checks.for_coupling_run(row)
    print()
    checks.report(res)
    checks.save(res, D)
    ex.add_checks(res)
    ex.result(R_c=row["R_c"], J_clamp_BA=row["J_clamp_BA"], J_eff=row["J_eff"], eta=row["eta"])
    print(f"\nОтчёт: {rel(os.path.join(D, 'report.md'))}")
    if save:
        registry.register_coupling(row, coupling.SUMMARY_FIELDS)


def cmd_couple(a, ex):
    from pbit.measure import coupling
    from pbit.util import parse_ohm, fmt_ohm
    Rc = parse_ohm(a.R)
    Rs = parse_ohm(a.Rs) if a.Rs else None
    ex.bits = (a.bitA, a.bitB)
    name = time.strftime("%Y-%m-%d_%H%M") + f"_A{a.bitA}_B{a.bitB}_R{fmt_ohm(Rc)}_{a.dir}" + ("_sim" if a.sim else "")
    if a.save and not a.sim:
        D = os.path.join(COUPLING_RUNS, name)
        if os.path.exists(D):
            sys.exit(f"{D} уже есть")
    else:
        D = os.path.join(TMP, "coupling", name)
        shutil.rmtree(D, ignore_errors=True)
    if a.sim:
        from pbit.hw.fake import FakeBench
        b = FakeBench(Rc, R_s=Rs or 10e3, R_out=parse_ohm(a.Rout), node=a.node, direction=a.dir, vswing=a.vswing or 3500.0, J_par=a.sim_jpar, eta=a.sim_eta)
        b.fw_version = ex.fw = "имитатор"
    else:
        b = connect(a, ex)
    ex.set_dir(D)
    meta = dict(bit_A=a.bitA, bit_B=a.bitB, R_c=Rc, R_s=Rs, R_out=parse_ohm(a.Rout), node=a.node, dir=a.dir, vswing_mV=a.vswing, note=a.note,
                grid=False if a.no_grid else None, sim=a.sim,
                wiring=(f"dir={a.dir}, node=sig: выход источника → R_out → R_c → вход шума (+) компаратора мишени, "
                        "шум мишени → R_s → тот же вход; ЦАП → порог (−)") if a.node == "sig" else
                       f"dir={a.dir}, node=th: выход источника → R_out → R_c → узел порога мишени; ЦАП мишени → R_s → тот же узел")
    print(f"Связь через R_c = {fmt_ohm(Rc)}, направление {a.dir}, режим {'quick' if a.quick else 'full'}: {rel(D)}")
    coupling.measure_pair(b, D, "quick" if a.quick else "full", meta, log=ex.log)
    coupling_finish(D, a.save and not a.sim, ex)


def cmd_couple_analyze(a, ex):
    coupling_finish(ex.set_dir(a.dir), a.save, ex)


def cmd_couple_summary(a, ex):
    from pbit.analysis import coupling
    roots = [COUPLING_RUNS] if not a.dir else [os.path.abspath(a.dir)]
    dirs = sorted(d for r in roots for d in glob.glob(os.path.join(r, "*")) if os.path.exists(os.path.join(d, "results.json")))
    if a.bits:
        dirs = [d for d in dirs if (json.load(open(os.path.join(d, "meta.json"))).get("bit_A"),
                                    json.load(open(os.path.join(d, "meta.json"))).get("bit_B")) == tuple(a.bits)]
    if not dirs:
        sys.exit("Нет прогонов связи с results.json")
    out = os.path.abspath(a.dir) if a.dir else COUPLING_RUNS
    res = coupling.summarize_runs(dirs, os.path.join(out, "summary_J_vs_R.png"), os.path.join(out, "summary.md"))
    registry.print_rows([coupling.summary_row(d, ROOT) for d in dirs],
                        cols=("run", "R_c", "dir", "J_clamp_BA", "J_theory_BA", "J_clamp_AB", "J_eff", "dJ_eff", "J_inst", "eta"))
    for tgt, r in (res or {}).items():
        print(f"мишень {tgt}: ΔV0 = ({r['slope_mV']:+.0f} ± {r['dslope']:.0f}) мВ · g {r['offset_mV']:+.1f} мВ"
              + (f", эффективный размах / измеренный = {r['ratio_to_vswing']:.3f}" if r.get("ratio_to_vswing") else ""))
        ex.result(**{f"slope_{tgt}": f"{r['slope_mV']:+.0f}±{r['dslope']:.0f}"})
    print(f"Сводка: {rel(os.path.join(out, 'summary.md'))}")


# ---------------------------------------------------------------- журнал и скрипты
def cmd_journal(a, ex):
    rows = read_journal()
    if a.bit:
        rows = [r for r in rows if a.bit in r["bits"].split()]
    if a.cmd:
        rows = [r for r in rows if f" {a.cmd}" in r["command"]]
    rows = rows[-a.n:]
    if not rows:
        print("(журнал пуст)"); return
    for r in rows:
        print(f"{r['time']}  {r['status']:<10} {r['duration_s']:>5} с  {r['command']}")
        extra = "  ".join(x for x in (r["dir"], r["summary"], r["checks"] and "проверки: " + r["checks"]) if x)
        if extra:
            print(f"{'':21}{extra}")


def script_list():
    out = []
    for p in sorted(glob.glob(os.path.join(SCRIPTS, "*.py"))):
        nm = os.path.splitext(os.path.basename(p))[0]
        if nm.startswith("_"):
            continue
        doc = ""
        for line in open(p, encoding="utf-8"):
            line = line.strip().strip('"').strip()
            if line and not line.startswith(("#", "import", "from")):
                doc = line; break
        out.append((nm, doc))
    return out


def cmd_run(a):
    if not a.script:
        print("Скрипты в scripts/ (запуск: python3 -m pbit run <имя> [аргументы]):")
        for nm, doc in script_list():
            print(f"  {nm:<24} {doc}")
        print("Новый скрипт: cp scripts/_template.py scripts/<имя>.py  (см. docs/guides/new_script.md)")
        return
    p = os.path.join(SCRIPTS, a.script if a.script.endswith(".py") else a.script + ".py")
    if not os.path.exists(p):
        sys.exit(f"Нет скрипта {rel(p)}. Список: python3 -m pbit run")
    sys.argv = [p] + a.args
    runpy.run_path(p, run_name="__main__")


# ---------------------------------------------------------------- разбор аргументов
def build_parser():
    ap = argparse.ArgumentParser(prog="python3 -m pbit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=None, help="по умолчанию первый /dev/ttyUSB* или /dev/ttyACM*")
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("check", help="живы ли биты (5 с)"); p.set_defaults(f=cmd_check)
    p = sp.add_parser("measure", help="полный или быстрый съём одного-двух битов")
    p.add_argument("bitA", help="номер бита на канале A (GPIO25→вход, выход→GPIO34); '-' если пусто")
    p.add_argument("bitB", help="номер бита на канале B (GPIO26→вход, выход→GPIO35); '-' если пусто")
    p.add_argument("--save", action="store_true", help="сохранить в data/runs и добавить в общий реестр")
    p.add_argument("--quick", action="store_true", help="быстрый съём ~1 мин (без наводок, дрейфа, фильтра PCNT)")
    p.add_argument("--note", default="", help="комментарий в реестр, например 'после замены резистора'")
    p.add_argument("--drift-min", type=float, default=None, help="длительность записи дрейфа, мин (full: 5)")
    p.set_defaults(f=cmd_measure)
    p = sp.add_parser("analyze", help="пересчитать прогон"); p.add_argument("dir"); p.add_argument("--save", action="store_true")
    p.set_defaults(f=cmd_analyze)
    p = sp.add_parser("register", help="занести прогон в реестр"); p.add_argument("dir"); p.add_argument("bitA"); p.add_argument("bitB")
    p.add_argument("--note", default=""); p.set_defaults(f=cmd_register)
    p = sp.add_parser("list", help="реестр измерений"); p.add_argument("--bit", default=None); p.set_defaults(f=cmd_list, nolog=True)
    p = sp.add_parser("couple", help="пара, связанная резистором (docs/plans/coupling_plan.md)")
    p.add_argument("bitA"); p.add_argument("bitB")
    p.add_argument("--R", required=True, help="резистор связи R_c (в схеме two_pbits — R1 на плате links, 100k); inf — без резистора (фон)")
    p.add_argument("--node", default="sig", choices=["sig", "th"],
                   help="sig (по умолчанию, схема two_pbits, вариант v1/pos1): связь на вход шума (+) компаратора мишени, J > 0; "
                        "th (схема two_pbits_neg, вариант neg1/neg2): связь на пороговый (−) вход, J < 0")
    p.add_argument("--Rs", default="10k", help="sig: резистор от усилителя шума к входу компаратора (R10 = 10k); "
                                               "th: резистор от ЦАП к узлу порога. По умолчанию 10k")
    p.add_argument("--Rout", default="0", help="резистор между выходом компаратора источника и R_c: 0, если связь берётся "
                                                "с OUT'1/OUT'2 (как в схемах two_pbits); 10k, если с OUT1/OUT2 (через R14)")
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
    p = sp.add_parser("couple-analyze", help="пересчитать прогон связи"); p.add_argument("dir"); p.add_argument("--save", action="store_true")
    p.set_defaults(f=cmd_couple_analyze)
    p = sp.add_parser("couple-summary", help="сводка J(R)")
    p.add_argument("--dir", default=None, help="папка с прогонами (по умолчанию data/coupling)")
    p.add_argument("--bits", nargs=2, default=None); p.set_defaults(f=cmd_couple_summary)
    p = sp.add_parser("journal", help="журнал запусков")
    p.add_argument("-n", type=int, default=20, help="сколько последних записей (по умолчанию 20)")
    p.add_argument("--bit", default=None); p.add_argument("--cmd", default=None, help="только эта команда, например measure")
    p.set_defaults(f=cmd_journal, nolog=True)
    p = sp.add_parser("run", help="запустить скрипт из scripts/")
    p.add_argument("script", nargs="?"); p.add_argument("args", nargs=argparse.REMAINDER)
    p.set_defaults(f=cmd_run, raw=True)
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    if getattr(a, "raw", False):            # run: скрипт сам ведёт свой журнал
        return a.f(a)
    with experiment(a.cmd, journal=not getattr(a, "nolog", False)) as ex:
        a.f(a, ex)
