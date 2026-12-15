"""Связь с измерительной прошивкой ESP32 (firmware/, окружение bench) по USB.

Класс Bench — тонкая обёртка над текстовыми командами прошивки: set, filt, meas, cap, pc, vd, ver, ping.
open_bench() находит порт и даёт понятные сообщения об ошибках.
"""
import glob, sys, time
import numpy as np
import serial


class Bench:
    def __init__(self, port, baud=921600):
        self.s = serial.Serial(port, baud, timeout=2)
        time.sleep(0.3)
        self.s.reset_input_buffer()
        for _ in range(10):
            self.s.write(b"ping\n")
            if self._readline(1.0) == "PONG":
                break
        else:
            raise RuntimeError("нет ответа от прошивки bench")
        self.s.reset_input_buffer()

    def _readline(self, timeout=10.0):
        self.s.timeout = timeout
        return self.s.readline().decode(errors="replace").strip()

    def _cmd(self, line, key, timeout=30.0):
        self.s.write((line + "\n").encode())
        t0 = time.time()
        while time.time() - t0 < timeout:
            l = self._readline(timeout)
            if l.startswith(key):
                return l
            if l.startswith("ERR"):
                raise RuntimeError(l)
        raise TimeoutError(line)

    @staticmethod
    def _kv(line):
        d = {}
        for tok in line.split()[1:]:
            if "=" in tok:
                k, v = tok.split("=", 1)
                d[k] = int(v)
        return d

    def set(self, a, b, settle=0.03):
        self._cmd(f"set {int(a)} {int(b)}", "OK set")
        time.sleep(settle)

    def filt(self, ns):
        self._cmd(f"filt {int(ns)}", "OK filt")

    def meas(self, N, dt_ns):
        return self._kv(self._cmd(f"meas {int(N)} {int(dt_ns)}", "MEAS", timeout=60))

    def pc(self, ms):
        return self._kv(self._cmd(f"pc {int(ms)}", "PC", timeout=ms / 1000 + 10))

    def cap(self, N, dt_ns):
        hdr = self._kv(self._cmd(f"cap {int(N)} {int(dt_ns)}", "CAP", timeout=60))
        chunks = []
        while True:
            l = self._readline(10)
            if l == "END":
                break
            chunks.append(l)
        raw = np.frombuffer(bytes.fromhex("".join(chunks)), dtype=np.uint8)
        s = np.stack([(raw >> (2 * k)) & 3 for k in range(4)], axis=1).reshape(-1)[: hdr["N"]]
        hdr["a_bits"] = (s & 1).astype(np.uint8)
        hdr["b_bits"] = ((s >> 1) & 1).astype(np.uint8)
        return hdr


    def version(self):
        """Версия прошивки (команда ver). Старая прошивка без ver отвечает ERR — тогда 'bench v1'."""
        self.s.reset_input_buffer()
        self.s.write(b"ver\n")
        t0 = time.time()
        while time.time() - t0 < 1.0:
            l = self._readline(0.5)
            if l.startswith("VER"):
                return l[4:].strip()
            if l.startswith("ERR"):
                break
        return "bench v1"


def find_port(p=None):
    if p:
        return p
    ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    if not ports:
        sys.exit("ESP32 не найдена: нет /dev/ttyUSB* и /dev/ttyACM*")
    return ports[0]


def open_bench(port=None):
    port = find_port(port)
    try:
        return Bench(port)
    except serial.SerialException as e:
        sys.exit(f"Порт {port} занят или недоступен ({e}).\n"
                 f"Закройте монитор PlatformIO / другой терминал на этом порту. Кто держит порт: fuser -v {port}")
    except RuntimeError:
        sys.exit(f"На {port} не отвечает прошивка стенда. Залейте её: cd firmware && pio run -e bench -t upload")
