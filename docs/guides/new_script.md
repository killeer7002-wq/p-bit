# Как добавить свой скрипт обработки

Коротко: скопировать шаблон, написать обработку, запустить. Логи, журнал и проверки уже подключены.

```bash
cp scripts/_template.py scripts/compare_bits.py     # 1. копия шаблона
# 2. поменять первую строку описания и блок «здесь ваша обработка»
python3 -m pbit run                                 # 3. скрипт появился в списке
python3 -m pbit run compare_bits --bit 3            # 4. запуск (или python3 scripts/compare_bits.py --bit 3)
python3 -m pbit journal -n 5                        # 5. он есть в журнале, с итогом и проверками
```

Готовый пример: `scripts/bit_history.py` строит историю V₀, V_T, τ одного бита по реестру.

---

## Что есть в библиотеке `pbit`

| модуль | что брать |
|---|---|
| `pbit.registry` | `read_registry()` — все строки `data/registry.csv`; `summarize(папка)` — строки по одному прогону; `print_rows(rows, cols)` — таблица в терминал |
| `pbit.util` | `load(папка, "results")` — json из папки прогона; `parse_ohm("100k")`, `fmt_ohm(1e5)`; `CalMap` — код ЦАП ↔ мВ по калибровке |
| `pbit.checks` | маленькие проверки с порогами (ниже) |
| `pbit.analysis.single` | `fit_sig`, `autocorr`, `xcorr`, `runs` (времена пребывания), `analyze(папка)` — весь анализ прогона `measure` |
| `pbit.analysis.coupling` | `fit_tanh`, `joint`, `tau_int`, `analyze_pair(папка)`, `summary_row` — анализ связи через резистор |
| `pbit.hw.bench` | `open_bench()` → объект `Bench` с методами `set(a, b)`, `meas(N, dt_ns)`, `cap(N, dt_ns)`, `pc(ms)`, `filt(ns)`, `version()` |
| `pbit.hw.fake` | `FakeBench` — имитатор стенда, чтобы проверить скрипт без ESP32 |
| `pbit.paths` | `DATA`, `RUNS`, `REGISTRY`, `JOURNAL`, `rel(путь)` |
| `pbit.log` | `experiment(...)` — логирование и журнал (ниже) |

---

## Проверки `pbit.checks`

Каждая проверка — функция, которая возвращает `Check(name, ok, value, limit, msg)`. `ok` бывает `True`, `False`
или `None` («нет данных», не считается ни за, ни против).

| функция | что проверяет | порог по умолчанию |
|---|---|---|
| `bit_switches(p)` | доля единиц на развёртке проходит от >0.9 до <0.1 | 0.1 / 0.9 |
| `tau_in_range(tau_us)` | время корреляции в разумных пределах | 1…100 мкс |
| `tanh_symmetric(asym)` | V_T слева / справа ≈ 1 | 1 ± 0.25 |
| `drift_small(drift_mV, vt_mV)` | дрейф порога много меньше V_T | < 25 % V_T |
| `independent(rho, sigma)` | два несвязанных бита независимы | \|ρ\| < 2σ |
| `v0_matched(v0a, v0b, vt)` | пороги пары близки | \|ΔV₀\| < 0.25·V_T |
| `coupling_significant(J, dJ)` | связь заметна | \|J\| > 2σ |

Наборы: `for_single_run(rows)` вызывается после каждого `measure`/`analyze`, `for_coupling_run(row)` — после `couple`.
Результат печатается, пишется в `checks.json` в папке прогона и в журнал.

**Новая проверка** — одна функция в `pbit/checks.py`:

```python
def flips_enough(flips_per_s, minimum=10_000, label="бит"):
    """Бит переключается достаточно часто для сети."""
    f = _num(flips_per_s)
    if f is None:
        return Check(f"flips[{label}]", None, msg="нет данных")
    return Check(f"flips[{label}]", f >= minimum, f, minimum, f"{f:.0f} переключений/с (нужно ≥ {minimum})")
```

Чтобы она запускалась после каждого `measure`, добавьте её в `for_single_run`.

---

## Логирование `pbit.log`

```python
from pbit.log import experiment

with experiment("compare_bits", bits=("3", "7")) as ex:
    out = ex.set_dir("data/analysis/compare_bits")   # своя папка: туда пишется run.log
    ex.log("считаю…")             # печать с отметкой времени [   12 с]
    ex.result(dV0_mV=6.1)          # главные числа -> журнал
    ex.add_checks(res)             # итог проверок -> журнал
```

Что получится:

| где | что |
|---|---|
| терминал | всё как обычно |
| `data/logs/<дата>.log` | весь вывод всех запусков за день, с заголовком: время, команда, git-коммит |
| `<папка>/run.log` | весь вывод этого запуска (если вызван `set_dir`) |
| `<папка>/meta.json` → `provenance` | команда, git-коммит (`+правки`, если были несохранённые изменения), версия прошивки, версии python/numpy/scipy, длительность, итог |
| `data/journal.csv` | одна строка на запуск: время, длительность, команда, биты, итог (`ok`, `ошибка: …`, `прерван (Ctrl+C)`), папка, главные числа, проверки |

Журнал смотреть так:

```bash
python3 -m pbit journal                  # последние 20 запусков
python3 -m pbit journal --bit 3          # всё, что делали с битом 3
python3 -m pbit journal --cmd couple -n 50
```

`journal.csv` — обычный CSV, его можно открыть в LibreOffice или `pandas.read_csv`.

---

## Проверить код без железа

```bash
python3 -m pytest tests/                 # нужен pytest: sudo apt install python3-pytest
python3 -m pbit couple 1 2 --R 330k --sim --quick    # весь путь couple на имитаторе
```
