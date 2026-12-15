#!/usr/bin/env python3
"""Generate exact Ising weights. Spins are s = 2*x - 1."""

import argparse
from fractions import Fraction
from itertools import combinations
import json
from math import lcm


SIZE = 13
LIMIT = 528
FIXED_LIMIT = 110
PRIMES = (19, 17, 13, 11, 7, 5, 3)
ODD_WEIGHTS = (1, 2, 4, 8, 16, 27, 28)
EVEN_WEIGHTS = (1, 2, 4, 8, 16, 32, 64, 68, 69)


class Network:
    def __init__(self, names, constant, weights):
        # E = C - sum(h_i*s_i) - sum_{i<j}(J_ij*s_i*s_j).
        center = constant + Fraction(sum(weights), 2)
        self.names = names
        self.constant = center**2 + sum(Fraction(w, 2)**2 for w in weights)
        self.h = [-w * center for w in weights]
        self.j = [[Fraction(0) for _ in weights] for _ in weights]
        for i, j in combinations(range(SIZE), 2):
            self.link(i, j, -Fraction(weights[i] * weights[j], 2))

    def link(self, i, j, weight):
        self.j[i][j] += weight
        self.j[j][i] += weight

    def qubo_term(self, weight, i, j=None):
        """Add weight*x_i or weight*x_i*x_j to the energy."""
        if j is None:
            half = Fraction(weight, 2)
            self.constant += half
            self.h[i] -= half
            return
        quarter = Fraction(weight, 4)
        self.constant += quarter
        self.h[i] -= quarter
        self.h[j] -= quarter
        self.link(i, j, -quarter)

    def export(self, n, definition):
        scale = lcm(self.constant.denominator, *(h.denominator for h in self.h),
                    *(j.denominator for row in self.j for j in row))
        return {
            "N": n,
            "definition": definition,
            "convention": "s_i = 2*x_i - 1; E = C - sum(h_i*s_i) - sum_{i<j}(J_ij*s_i*s_j)",
            "p_bits": self.names,
            "scale": scale,
            "C_integer": int(self.constant * scale),
            "h_integer": [int(h * scale) for h in self.h],
            "J_integer": [[int(j * scale) for j in row] for row in self.j],
        }


def programmable(n):
    if n % 2 == 0:
        names = [f"b{i}" for i in range(9)] + [f"unused{i}" for i in range(4)]
        network = Network(names, -n // 2, EVEN_WEIGHTS + (0,) * 4)
        definition = {"mode": "even", "A": 2, "B_bit_weights": EVEN_WEIGHTS}
        return network, definition

    names = [f"y{i}" for i in range(6)] + [f"b{i}" for i in range(7)]
    targets = [(Fraction(n, p) - 3) / 2 for p in PRIMES]
    selector_weights = tuple(left - right for left, right in zip(targets, targets[1:]))
    network = Network(names, -targets[0], selector_weights + ODD_WEIGHTS)
    for i in range(5):
        # A valid selection is 111...000, including the two endpoints.
        network.qubo_term(1, i + 1)
        network.qubo_term(-1, i, i + 1)
    definition = {
        "mode": "odd",
        "A_by_number_of_leading_ones": PRIMES,
        "B_offset": 3,
        "B_bit_weights": tuple(2 * w for w in ODD_WEIGHTS),
    }
    return network, definition


def fixed(n):
    if n % 2 == 0:
        return programmable(n)

    # A = 3 + 2*x + 4*y.
    # B = 3 + 2*x + 4*b0 + 8*b1 + 16*b2 for N == 1 mod 4.
    # B = 5 - 2*x + 4*b0 + 8*b1 + 16*b2 for N == 3 mod 4.
    b_constant, b_x = (3, 2) if n % 4 == 1 else (5, -2)
    pairs = [(0, 1)] + [(i, j) for i in range(2) for j in range(2, 5)]
    names = ["x", "y", "b0", "b1", "b2"]
    names += [f"z_{names[i]}_{names[j]}" for i, j in pairs]
    names += ["unused0"]
    b_weights = (4, 8, 16)
    weights = (2 * b_constant + 5 * b_x, 4 * b_constant)
    weights += tuple(3 * w for w in b_weights)
    weights += (4 * b_x,) + tuple(a * w for a in (2, 4) for w in b_weights)
    network = Network(names, 3 * b_constant - n, weights + (0,))

    for z, (i, j) in enumerate(pairs, start=5):
        # x_i*x_j - 2*x_i*z - 2*x_j*z + 3*z is zero iff z = x_i*x_j.
        network.qubo_term(1, i, j)
        network.qubo_term(-2, i, z)
        network.qubo_term(-2, j, z)
        network.qubo_term(3, z)
    definition = {
        "mode": "fixed_odd",
        "N_mod_4": n % 4,
        "A": "3 + 2*x + 4*y",
        "B_offset": b_constant,
        "B_x_weight": b_x,
        "B_bit_weights": b_weights,
    }
    return network, definition


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("N", type=int)
    parser.add_argument("--fixed", action="store_true", help="fixed J within each input class")
    args = parser.parse_args()
    limit = FIXED_LIMIT if args.fixed else LIMIT
    if not 2 <= args.N <= limit:
        parser.error(f"N must be in 2..{limit}")
    builder = fixed if args.fixed else programmable
    network, definition = builder(args.N)
    print(json.dumps(network.export(args.N, definition), indent=2))


if __name__ == "__main__":
    main()
