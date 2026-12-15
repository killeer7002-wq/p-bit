#!/usr/bin/env python3
"""Старая точка входа. Оставлена, чтобы привычная команда не сломалась: python3 src/pbit.py … = python3 -m pbit …"""
import os, runpy, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
print("(src/pbit.py устарел, теперь: python3 -m pbit …)", file=sys.stderr)
sys.argv[0] = os.path.join(ROOT, "pbit", "__main__.py")
runpy.run_module("pbit", run_name="__main__", alter_sys=True)
