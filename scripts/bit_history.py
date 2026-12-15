#!/usr/bin/env python3
"""История одного бита по реестру: V0, V_T, τ от прогона к прогону, график в data/analysis/bit_history/."""
import argparse, os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                              # noqa: E402

from pbit import registry                       # noqa: E402
from pbit.log import experiment                 # noqa: E402
from pbit.paths import DATA, rel                # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("bit", help="номер бита, как в реестре")
    a = ap.parse_args()
    with experiment("bit_history", bits=(a.bit,)) as ex:
        out = ex.set_dir(os.path.join(DATA, "analysis", "bit_history"))
        rows = [r for r in registry.read_registry() if r["bit"] == a.bit and r.get("V0_mV")]
        if not rows:
            sys.exit(f"В реестре нет измерений бита {a.bit}")
        registry.print_rows(rows, cols=("run", "channel", "partner", "V0_mV", "VT_mV", "tau_us", "drift_span_mV"))
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 3, figsize=(12, 3.5))
        x = np.arange(len(rows))
        for k, (col, lab) in enumerate((("V0_mV", "V0, мВ"), ("VT_mV", "V_T, мВ"), ("tau_us", "τ, мкс"))):
            v = np.array([float(r[col]) if r[col] else np.nan for r in rows])
            ax[k].plot(x, v, "o-"); ax[k].set_ylabel(lab); ax[k].set_xticks(x, [r["run"][5:15] for r in rows], rotation=45, fontsize=7)
            ex.result(**{col: f"{np.nanmean(v):.2f}±{np.nanstd(v):.2f}"})
        fig.suptitle(f"бит {a.bit}: {len(rows)} прогонов"); fig.tight_layout()
        png = os.path.join(out, f"bit_{a.bit}.png"); fig.savefig(png, dpi=110)
        ex.log(f"график: {rel(png)}")


if __name__ == "__main__":
    main()
