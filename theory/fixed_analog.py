#!/usr/bin/env python3
"""Emit a single analog Ising matrix for all odd inputs, plus linear biases."""

import argparse
from itertools import product
import json
from math import isqrt


# Each block minimizes (B - N/p)^2, with B = offset + sum(w_i*x_i).
# B only needs to cover the cofactors for which this block is used.
BLOCKS = [
    (3, 3, (2, 4, 8, 16, 22)),
    (5, 5, (2, 4, 8, 12)),
    (7, 7, (4, 6, 12)),
    (11, 11, (2,)),
]
LIMIT = 168


def coefficients():
    names = [f"p{p}_b{i}" for p, _, weights in BLOCKS for i in range(len(weights))]
    matrix = [[0] * len(names) for _ in names]
    intercept = []
    slope = []
    decoding = []
    start = 0

    for p, offset, weights in BLOCKS:
        end = start + len(weights)
        center = offset + sum(weights) // 2
        for i, wi in enumerate(weights):
            intercept.append(-wi * center)
            slope.append({"numerator": wi, "denominator": p})
            for j, wj in enumerate(weights):
                if i != j:
                    matrix[start + i][start + j] = -(wi * wj) // 2
        decoding.append({
            "divisor": p,
            "p_bits": names[start:end],
            "B_offset": offset,
            "B_bit_weights": weights,
        })
        start = end

    return {
        "odd_input_limit": LIMIT,
        "convention": "s_i = 2*x_i - 1; I_i = h_i + sum(J_ij*s_j); h_i = h_offset_i + N*h_slope_i",
        "p_bits": names,
        "J": matrix,
        "h_offset": intercept,
        "h_slope": slope,
        "blocks": decoding,
    }


def verify():
    static = coefficients()
    start = 0
    exact_products = set()
    for p, offset, weights in BLOCKS:
        end = start + len(weights)
        for bits in product((0, 1), repeat=len(weights)):
            b = offset + sum(w * bit for w, bit in zip(weights, bits))
            exact_products.add(p * b)
            spins = [2 * bit - 1 for bit in bits]
            for i, wi in enumerate(weights):
                index = start + i
                slope = static["h_slope"][index]
                for n in range(3, LIMIT + 2, 2):
                    # Compare exact integer energy differences, scaled by p.
                    field = (p * static["h_offset"][index] + n * slope["numerator"] +
                             p * sum(j * s for j, s in zip(static["J"][index][start:end], spins)))
                    b_flipped = b - wi * spins[i]
                    delta = ((p * b_flipped - n)**2 - (p * b - n)**2) // p
                    assert delta == 2 * spins[i] * field
        start = end

    for n in range(3, LIMIT + 2, 2):
        composite = any(n % p == 0 for p in range(3, isqrt(n) + 1, 2))
        assert (n in exact_products) == (composite and n <= LIMIT), n
    print(f"Verified all odd inputs through {LIMIT}. First unsupported composite: {LIMIT + 1}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        verify()
    else:
        print(json.dumps(coefficients(), indent=2))


if __name__ == "__main__":
    main()
