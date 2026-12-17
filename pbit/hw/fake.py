"""Имитатор стенда: подражает прошивке bench, чтобы проверять программы без ESP32 (флаг --sim)."""
import math
import numpy as np

from pbit.analysis.coupling import stationary_gibbs


class FakeBench:
    """Подражает прошивке firmware (env bench) для двух p-битов, связанных резистором.

    Модель: tanh-сигмоиды в мВ, ЦАП 12.94 мВ/код с небольшой нелинейностью. Источник S сдвигает порог мишени T
    на −k·ΔV_out·x_S в мВ ЦАП, k = R_s/R_c. Паразитная связь J_par добавляется к обоим. В свободном режиме meas
    берёт отсчёты из стационарного распределения с эффективностью η (запаздывание отклика), cap — из цепочки
    с конечным τ, где запаздывание возникает само.
    """

    is_fake = True          # measure_pair не пишет калибровку имитатора в data/dac_cal.json

    def __init__(self, R_c, R_s=10e3, R_out=0.0, node="th", direction="AB", vswing=3500.0, V0=(1639., 1645.), VT=(89., 79.),
                 J_par=-0.09, eta=0.6, tau_us=10.0, seed=1):
        self.rng = np.random.default_rng(seed)
        from pbit.analysis.coupling import theory_gain
        self.k = theory_gain(dict(R_s=R_s, R_c=R_c, R_out=R_out, node=node))      # ΔV0 / ΔV_out со знаком
        self.dir = direction
        self.vs = vswing
        self.V0, self.VT = np.array(V0), np.array(VT)
        self.Jpar, self.eta, self.tau = J_par, eta, tau_us
        self.a = self.b_ = 128
        cc = np.arange(256)
        self.mvtab = cc * 11.9 + 80 + 6 * np.sin(cc / 7.0)

    # --- модель
    def _mv(self, c):
        return self.mvtab[int(c)]

    def _shift(self, tgt):     # сдвиг V0 мишени (мВ ЦАП) при выходе источника = 1 относительно 0
        linked = self.dir == "both" or self.dir == ("AB" if tgt == 1 else "BA")
        return self.k * self.vs if linked else 0.0

    def _p1(self, tgt, v, s_state, eta=1.0):
        d = self._shift(tgt) * eta
        h = (self.V0[tgt] + d * (s_state - 0.5) - v) / self.VT[tgt]   # tgt: 0=A, 1=B
        h += self.Jpar * (2 * s_state - 1) * eta
        return 0.5 * (1 + math.tanh(h))

    def _pinned(self, c):
        return c <= 5 or c >= 250

    def _stationary(self, eta):
        va, vb = self._mv(self.a), self._mv(self.b_)
        pA = [self._p1(0, va, s, eta) for s in (0, 1)]
        pB = [self._p1(1, vb, s, eta) for s in (0, 1)]
        P = np.zeros((2, 2))
        if self._pinned(self.a):
            xa = 1 if self.a <= 5 else 0
            P[xa, 1] = pB[xa]; P[xa, 0] = 1 - pB[xa]
            return P
        if self._pinned(self.b_):
            xb = 1 if self.b_ <= 5 else 0
            P[1, xb] = pA[xb]; P[0, xb] = 1 - pA[xb]
            return P
        # мгновенный J в стационарном распределении (Гиббс по 4 состояниям), с ослаблением η
        return stationary_gibbs(pA, pB)

    # --- команды прошивки
    def set(self, a, b, settle=0.0):
        self.a, self.b_ = int(a), int(b)

    def _cmd(self, line, key, timeout=0):
        n = int(line.split()[-1])
        va, vb = self._mv(self.a), self._mv(self.b_)
        noise = lambda: self.rng.normal(0, 2.0 / math.sqrt(max(n, 1)))
        return f"VD a={self.a} b={self.b_} mvA_x100={int(100 * (va + noise()))} mvB_x100={int(100 * (vb + noise()))} n={n}"

    @staticmethod
    def _kv(line):
        d = {}
        for tok in line.split()[1:]:
            if "=" in tok:
                k, v = tok.split("=", 1)
                d[k] = int(v)
        return d

    def meas(self, N, dt_ns):
        free = not (self._pinned(self.a) or self._pinned(self.b_))
        P = self._stationary(self.eta if free else 1.0)
        neff = int(max(1, N * min(1.0, dt_ns / 1000 / (2 * self.tau))))
        c = self.rng.multinomial(neff, [P[0, 0], P[0, 1], P[1, 0], P[1, 1]]) * (N / neff)
        n1, n2, n11 = int(c[2] + c[3]), int(c[1] + c[3]), int(c[3])
        return dict(a=self.a, b=self.b_, N=int(N), dt_ns=int(dt_ns), n1=n1, n2=n2, n11=n11, f1=0, f2=0, e1=0, e2=0,
                    cyc=int(N * max(dt_ns, 150) * 0.24), late=0, glitch=0)

    def cap(self, N, dt_ns):
        dt_us = max(dt_ns, 150) / 1000
        if dt_us >= 2 * self.tau:
            # шаг много больше τ: отсчёты независимы, берём их из того же распределения, что и meas
            P = self._stationary(self.eta).ravel()
            s = self.rng.choice(4, size=N, p=P / P.sum())          # 0: A0B0, 1: A0B1, 2: A1B0, 3: A1B1
            return dict(a=self.a, b=self.b_, N=N, dt_ns=dt_ns, cyc=int(N * dt_us * 240), late=0, e1=0, e2=0, glitch=0,
                        a_bits=(s >= 2).astype(np.uint8), b_bits=(s % 2).astype(np.uint8))
        pu = dt_us / self.tau
        va, vb = self._mv(self.a), self._mv(self.b_)
        pA = [self._p1(0, va, s) for s in (0, 1)]
        pB = [self._p1(1, vb, s) for s in (0, 1)]
        ua = self.rng.random(N) < pu; ub = self.rng.random(N) < pu
        ra = self.rng.random(N); rb = self.rng.random(N)
        A = np.zeros(N, np.uint8); B = np.zeros(N, np.uint8)
        xa, xb = 0, 0
        for i in range(N):
            if ua[i]:
                xa = 1 if ra[i] < pA[xb] else 0
            if ub[i]:
                xb = 1 if rb[i] < pB[xa] else 0
            A[i] = xa; B[i] = xb
        return dict(a=self.a, b=self.b_, N=N, dt_ns=dt_ns, cyc=int(N * dt_us * 240), late=0, e1=0, e2=0, glitch=0,
                    a_bits=A, b_bits=B)
