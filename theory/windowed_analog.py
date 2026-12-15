#!/usr/bin/env python3
"""Emit fixed Ising couplings and optional inputs for four quotient windows."""

import argparse
from fractions import Fraction
from itertools import product
import json


WIDTHS = (4, 3, 3, 3)


def fixed_matrix():
    names = [f"lane{lane}_b{i}" for lane, width in enumerate(WIDTHS, start=1)
             for i in range(width)]
    j = [[0] * len(names) for _ in names]
    lanes = []
    start = 0

    for number, width in enumerate(WIDTHS, start=1):
        weights = [2**i for i in range(width)]
        end = start + width
        for i, wi in enumerate(weights):
            for k, wk in enumerate(weights):
                if i != k:
                    j[start + i][start + k] = -(wi * wk) // 2
        lanes.append({"lane": number, "p_bits": names[start:end], "T_bit_weights": weights,
                      "T_max": sum(weights)})
        start = end

    return {
        "convention": "s=2*x-1; I_i=h_i+sum(J_ij*s_j); h_i=w_i*(U-T_max/2)",
        "U": "(N - p*B0)/(2*p)",
        "decode": "B=B0+2*T; accept only when N-p*B=0",
        "p_bits": names,
        "J": j,
        "lanes": lanes,
    }


def rational_string(value):
    return str(Fraction(value))


def input_settings(lanes, n, pairs):
    settings = []
    for lane, (p, b0) in zip(lanes, pairs):
        u = Fraction(n - p * b0, 2 * p)
        center = Fraction(lane["T_max"], 2)
        settings.append({
            "lane": lane["lane"],
            "p": p,
            "B0": b0,
            "B_max": b0 + 2 * lane["T_max"],
            "U": rational_string(u),
            "target_in_window": 0 <= u <= lane["T_max"],
            "h": [rational_string(w * (u - center)) for w in lane["T_bit_weights"]],
        })
    return settings


def verify():
    static = fixed_matrix()
    start = 0
    for lane in static["lanes"]:
        weights = lane["T_bit_weights"]
        end = start + len(weights)
        states = list(product((0, 1), repeat=len(weights)))
        b0 = 97
        for p in (3, 11, 101):
            for n in range(p * b0 - 4, p * (b0 + 2 * sum(weights)) + 5, 2):
                setting = input_settings([lane], n, [(p, b0)])[0]
                h = list(map(Fraction, setting["h"]))
                energies = []
                for bits in states:
                    spins = [2 * bit - 1 for bit in bits]
                    t = sum(w * bit for w, bit in zip(weights, bits))
                    residual = n - p * (b0 + 2 * t)
                    energies.append(residual**2)
                    for i, (w, s) in enumerate(zip(weights, spins)):
                        row = static["J"][start + i][start:end]
                        field = h[i] + sum(j * sj for j, sj in zip(row, spins))
                        flipped_residual = residual + 2 * p * w * s
                        assert Fraction(flipped_residual**2 - residual**2, 4 * p**2) == 2 * s * field
                expected = n % p == 0 and b0 <= n // p <= b0 + 2 * sum(weights)
                assert (min(energies) == 0) == expected
        start = end
    print("Verified fixed couplings and residuals for all four lanes.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--number", type=int)
    parser.add_argument("--lane", type=int, nargs=2, action="append", metavar=("P", "B0"))
    args = parser.parse_args()
    if args.verify:
        verify()
        return
    if args.lane or args.number is not None:
        if args.number is None or args.number < 3 or args.number % 2 == 0:
            parser.error("--number must be an odd integer of at least 3")
        if not args.lane or len(args.lane) > len(WIDTHS):
            parser.error("provide one to four --lane P B0 pairs")
        for p, b0 in args.lane:
            if min(p, b0) < 3 or p % 2 == 0 or b0 % 2 == 0:
                parser.error("P and B0 must be odd integers of at least 3")

    data = fixed_matrix()
    if args.number is not None:
        data["N"] = args.number
        data["input_settings"] = input_settings(data["lanes"], args.number, args.lane)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
