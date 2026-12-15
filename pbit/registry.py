"""Реестры и короткие отчёты.

data/registry.csv  — строка на каждый бит в каждом сохранённом прогоне measure
data/coupling.csv  — строка на каждый сохранённый прогон связи через резистор
"""
import csv, json, os

import numpy as np

from pbit.paths import ROOT, DATA, REGISTRY, COUPLING_REGISTRY, rel

FIELDS = ["run", "date", "mode", "bit", "channel", "partner",
          "V0_mV", "VT_mV", "VT_low_side_mV", "VT_high_side_mV", "asym",
          "tau_us", "flips_per_s", "drift_span_mV", "rho_partner", "rho_sigma", "coh_below_1kHz", "note", "path"]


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
    print(f"Добавлено в реестр {rel(REGISTRY)}: {len(rows)} строк(и)")



def register_coupling(row, fields):
    old = []
    if os.path.exists(COUPLING_REGISTRY):
        with open(COUPLING_REGISTRY, newline="") as f:
            old = [r for r in csv.DictReader(f) if r["run"] != row["run"]]
    with open(COUPLING_REGISTRY, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in old + [row]:
            w.writerow(r)
    print(f"Добавлено в {rel(COUPLING_REGISTRY)}")
