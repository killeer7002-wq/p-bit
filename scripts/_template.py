#!/usr/bin/env python3
"""Шаблон скрипта обработки: скопируйте в scripts/<имя>.py и замените эту строку описанием (её покажет `pbit run`).

Запуск:  python3 -m pbit run <имя> [аргументы]      или      python3 scripts/<имя>.py [аргументы]

Что даёт шаблон без лишней работы:
  - весь вывод пишется в data/logs/<дата>.log и в <папка результата>/run.log;
  - строка с итогом и проверками попадает в журнал data/journal.csv (смотреть: python3 -m pbit journal);
  - доступна вся библиотека: pbit.registry (реестр), pbit.checks (проверки), pbit.analysis (анализ).
"""
import argparse, os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # чтобы работал import pbit

from pbit import checks, registry               # noqa: E402
from pbit.log import experiment                 # noqa: E402
from pbit.paths import DATA                     # noqa: E402
#include "soc/gpio_reg.h"

def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bit", default=None, help="номер бита (как в реестре)")
    a = ap.parse_args()

    name = os.path.splitext(os.path.basename(__file__))[0]
    with experiment(name, bits=(a.bit,) if a.bit else None) as ex:
        out = ex.set_dir(os.path.join(DATA, "analysis", name))     # папка для графиков и таблиц этого скрипта

        rows = [r for r in registry.read_registry() if a.bit is None or r["bit"] == a.bit]
        ex.log(f"строк в реестре: {len(rows)}")

        # ---- здесь ваша обработка ----
        res = [checks.tau_in_range(r["tau_us"], label=f"{r['run']}:{r['bit']}") for r in rows]
        checks.report(res, log=ex.log)
        ex.add_checks(res)                       # итог проверок попадёт в журнал
        ex.result(n_runs=len(rows))              # главные числа — тоже в журнал
        ex.log(f"результаты в {out}")


if __name__ == "__main__":
    main()
