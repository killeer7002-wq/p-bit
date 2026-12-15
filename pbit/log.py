"""Логирование действий и результатов.

Каждый запуск (команда `python3 -m pbit …` или скрипт из scripts/) оборачивается в experiment(). Он:
  1. дублирует весь вывод терминала в data/logs/<дата>.log (журнал дня) и, если у запуска есть папка
     результатов, в <папка>/run.log;
  2. дописывает в <папка>/meta.json раздел "provenance": команда, git-коммит (и были ли несохранённые правки),
     версия прошивки, версии python/numpy/scipy, время начала и конца, итог;
  3. добавляет строку в data/journal.csv: когда, что запускали, биты, итог (ok / ошибка / прерван),
     длительность, папка, главные числа и итог проверок.

Пример (так устроен scripts/_template.py):

    from pbit.log import experiment
    with experiment("compare_bits", bits=("3", "7")) as ex:
        ex.set_dir("data/analysis/compare_3_7")   # необязательно: своя папка с run.log
        ex.log("считаю…")                         # печать с отметкой времени
        ex.result(dV0_mV=6.1)                      # попадёт в журнал
        ex.add_checks([...])                       # результаты pbit.checks
"""
import csv, json, os, platform, shlex, subprocess, sys, time, traceback

from pbit import paths

JOURNAL_FIELDS = ["time", "duration_s", "command", "bits", "status", "dir", "summary", "checks", "git", "fw"]


def git_state():
    """'abc1234' или 'abc1234+правки' (есть незакоммиченные изменения в отслеживаемых файлах); '' если git нет."""
    try:
        h = subprocess.run(["git", "-C", paths.ROOT, "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=5).stdout.strip()
        if not h:
            return ""
        dirty = subprocess.run(["git", "-C", paths.ROOT, "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=5).stdout.strip()
        return h + ("+правки" if dirty else "")
    except Exception:
        return ""


def _versions():
    v = {"python": platform.python_version()}
    for m in ("numpy", "scipy", "matplotlib", "serial"):
        mod = sys.modules.get(m)
        if mod is not None:
            v[m] = getattr(mod, "__version__", getattr(mod, "VERSION", "?"))
    return v


class _Tee:
    """Поток, который пишет и в терминал, и в открытые лог-файлы."""

    def __init__(self, stream, files):
        self.stream, self.files = stream, files

    def write(self, s):
        self.stream.write(s)
        for f in self.files:
            f.write(s)
        return len(s)

    def flush(self):
        self.stream.flush()
        for f in self.files:
            f.flush()

    def __getattr__(self, k):            # isatty, encoding и т.п. — как у терминала
        return getattr(self.stream, k)


class Experiment:
    def __init__(self, name, bits=None, argv=None, journal=True):
        self.name = name
        self.bits = bits
        self.argv = list(sys.argv if argv is None else argv)
        self.journal = journal
        self.dir = None
        self.fw = ""
        self.summary = {}
        self.checks = []
        self.files = []

    # ---- что вызывают команды и скрипты
    def set_dir(self, D):
        """Папка результатов этого запуска: туда пишется run.log и provenance в meta.json."""
        self.dir = os.path.abspath(D)
        os.makedirs(self.dir, exist_ok=True)
        f = open(os.path.join(self.dir, "run.log"), "a", encoding="utf-8")
        f.write(self._header())
        self.files.append(f)
        return self.dir

    def log(self, msg):
        print(f"[{time.time() - self.t0:5.0f} с] {msg}", flush=True)

    def result(self, **kv):
        self.summary.update(kv)

    def add_checks(self, checks):
        self.checks.extend(checks)

    # ---- внутреннее
    def _cmdline(self):
        a = self.argv
        if a and a[0].endswith(("__main__.py", os.path.join("pbit", "cli.py"))):
            a = ["-m", "pbit"] + a[1:]
        elif a:
            a = [os.path.relpath(a[0], paths.ROOT) if os.path.isabs(a[0]) else a[0]] + a[1:]
        return "python3 " + " ".join(shlex.quote(x) for x in a)

    def _header(self):
        return (f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(self.t0))}  {self.command}"
                f"  (git {self.git or '—'})\n")

    def __enter__(self):
        self.t0 = time.time()
        self.command = self._cmdline()
        self.git = git_state()
        os.makedirs(paths.LOGS, exist_ok=True)
        day = open(os.path.join(paths.LOGS, time.strftime("%Y-%m-%d") + ".log"), "a", encoding="utf-8")
        day.write(self._header())
        self.files.append(day)
        self._out, self._err = sys.stdout, sys.stderr
        sys.stdout = _Tee(self._out, self.files)
        sys.stderr = _Tee(self._err, self.files)
        return self

    def __exit__(self, et, ev, tb):
        if et is None or (et is SystemExit and ev.code in (None, 0)):
            status = "ok"
        elif et is KeyboardInterrupt:
            status = "прерван (Ctrl+C)"
        elif et is SystemExit:
            status = f"остановлен: {str(ev.code).splitlines()[0][:120]}"
        else:
            status = f"ошибка: {et.__name__}: {str(ev).splitlines()[0][:120] if str(ev) else ''}"
        if et is not None and et is not SystemExit:
            for f in self.files:                       # трассировку — в логи (в терминал её напечатает python)
                f.write("".join(traceback.format_exception(et, ev, tb)))
        t1 = time.time()
        for f in self.files:
            f.write(f"===== итог: {status}, {t1 - self.t0:.0f} с\n")
        sys.stdout, sys.stderr = self._out, self._err
        for f in self.files:
            f.close()
        if self.dir:
            self._write_provenance(status, t1)
        if self.journal:
            self._write_journal(status, t1)
        return False

    def _checks_text(self):
        if not self.checks:
            return ""
        done = [c for c in self.checks if c.ok is not None]
        bad = [c.name for c in done if not c.ok]
        return f"{len(done) - len(bad)}/{len(done)} ✓" + (f"; ✗ {', '.join(bad)}" if bad else "")

    def _write_provenance(self, status, t1):
        p = os.path.join(self.dir, "meta.json")
        try:
            meta = json.load(open(p)) if os.path.exists(p) else {}
        except Exception:
            return
        meta["provenance"] = dict(command=self.command, git=self.git, fw=self.fw, host=platform.node(),
                                  started=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.t0)),
                                  duration_s=round(t1 - self.t0, 1), status=status, versions=_versions())
        if os.path.exists(p) or self.summary:
            json.dump(meta, open(p, "w"), indent=1, ensure_ascii=False, default=str)

    def _write_journal(self, status, t1):
        new = not os.path.exists(paths.JOURNAL)
        os.makedirs(paths.DATA, exist_ok=True)
        row = {"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.t0)),
               "duration_s": f"{t1 - self.t0:.0f}", "command": self.command,
               "bits": " ".join(b or "-" for b in self.bits) if self.bits else "",
               "status": status, "dir": paths.rel(self.dir) if self.dir else "",
               "summary": "; ".join(f"{k}={v}" for k, v in self.summary.items()),
               "checks": self._checks_text(), "git": self.git, "fw": self.fw}
        with open(paths.JOURNAL, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=JOURNAL_FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)


def experiment(name, bits=None, argv=None, journal=True):
    """Контекст одного запуска: лог в файлы + строка в data/journal.csv. См. пример в начале модуля."""
    return Experiment(name, bits=bits, argv=argv, journal=journal)


def read_journal():
    if not os.path.exists(paths.JOURNAL):
        return []
    with open(paths.JOURNAL, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
