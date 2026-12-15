"""Все пути проекта в одном месте. Папка data/ не в git: бэкапьте её отдельно."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
RUNS = os.path.join(DATA, "runs")                    # сохранённые прогоны measure --save
TMP = os.path.join(DATA, "tmp")                      # пробные прогоны, затираются
REGISTRY = os.path.join(DATA, "registry.csv")        # реестр одиночных измерений
COUPLING_RUNS = os.path.join(DATA, "coupling")       # прогоны связи через резистор
COUPLING_REGISTRY = os.path.join(DATA, "coupling.csv")
JOURNAL = os.path.join(DATA, "journal.csv")          # журнал всех запусков
LOGS = os.path.join(DATA, "logs")                    # полный вывод всех запусков по дням
SCRIPTS = os.path.join(ROOT, "scripts")


def rel(p):
    """Путь относительно корня проекта (для сообщений и реестров)."""
    return os.path.relpath(p, ROOT)
