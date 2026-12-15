"""p-bit: измерение и анализ вероятностных битов.

Части библиотеки:
  pbit.hw          связь с ESP32 (Bench) и имитатор (FakeBench)
  pbit.measure     сценарии съёма: single (measure), coupling (couple)
  pbit.analysis    анализ: single, coupling
  pbit.checks      маленькие проверки с порогами (✓/✗)
  pbit.log         логирование и журнал запусков (experiment)
  pbit.registry    реестры data/registry.csv и data/coupling.csv, отчёты
  pbit.paths       пути к data/, runs/, журналу

Запуск команд: python3 -m pbit --help
"""
__version__ = "2.0"
