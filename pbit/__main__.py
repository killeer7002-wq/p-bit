"""python3 -m pbit ... — точка входа. Сначала проверяем, что пакеты установлены."""
import sys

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

from pbit.cli import main  # noqa: E402

main()
