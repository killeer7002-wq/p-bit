"""Проверки кода без железа: python3 -m pytest tests/   (нужен pytest: pip install pytest или apt install python3-pytest)"""
import math, os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pbit import checks                              # noqa: E402
from pbit.util import parse_ohm, fmt_ohm             # noqa: E402


def test_parse_ohm():
    assert parse_ohm("100k") == 1e5
    assert parse_ohm("4.7к") == 4700
    assert parse_ohm("1M") == 1e6
    assert math.isinf(parse_ohm("inf"))
    assert fmt_ohm(1e5) == "100k"


def test_checks():
    assert checks.independent(0.001, 0.002).ok is True
    assert checks.independent(-0.089, 0.002).ok is False
    assert checks.drift_small(2.9, 89).ok is True
    assert checks.drift_small("", 89).ok is None
    assert checks.bit_switches([1.0, 0.5, 0.0]).ok is True
    assert checks.bit_switches([1.0, 1.0, 0.98]).ok is False
    n_ok, n = checks.report([checks.independent(0, 1), checks.drift_small(None, 1)], log=lambda s: None)
    assert (n_ok, n) == (1, 1)


def test_coupling_on_simulator(tmp_path):
    """Полный цикл couple на имитаторе: съём → анализ → строка сводки. Ожидаем антиферромагнитную связь J < 0."""
    from pbit.hw.fake import FakeBench
    from pbit.measure.coupling import measure_pair
    from pbit.analysis.coupling import analyze_pair, summary_row
    D = str(tmp_path / "run")
    b = FakeBench(1e5, R_s=10e3, direction="AB", vswing=3500.0)
    measure_pair(b, D, "quick", dict(bit_A="3", bit_B="7", R_c=1e5, R_s=10e3, dir="AB", vswing_mV=3500.0, note=""),
                 log=lambda s: None)
    analyze_pair(D, make_figs=False)
    row = summary_row(D, str(tmp_path))
    assert float(row["J_clamp_BA"]) < 0
    assert float(row["J_eff"]) < 0
