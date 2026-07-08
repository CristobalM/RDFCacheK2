#!/usr/bin/env python3
"""
Mobile energy model: does keeping data as a compact K2-tree drain the battery?

The naive worry is "K2-trees add CPU work, so on a phone they drain battery."
That's only true if the alternative *also* fits in RAM. What actually costs
energy on a phone is not the ALU work of a decode -- it's flash reads and, above
all, the cellular radio. This tool quantifies energy-per-query and
energy-per-sync so you can see when compactness *saves* battery despite the extra
compute.

It combines:
  * measured K2 decode time and byte sizes (from k2_vs_btree_results.csv),
  * device energy constants (CPU power, flash-read energy, radio energy/byte),
and reports three regimes:
  1. Both structures resident in RAM   -> B+tree wins (K2's CPU is pure cost).
  2. K2 fits in RAM, B+tree spills to flash -> K2 wins (RAM decode << flash read).
  3. Syncing the graph over the radio  -> K2 wins big (48x fewer bytes).

All constants are order-of-magnitude defaults you should override with your
device's measured figures; the argument rests on the *ratios*, not exact values.

Energy hierarchy used for defaults (approx., widely-cited orders of magnitude):
  cache-resident op ~pJ  <  DRAM ~nJ  <  flash random read ~uJ  <  radio ~uJ/byte

Usage:
    python3 benchmarks/mobile_energy_model.py
    python3 benchmarks/mobile_energy_model.py --row 4M --dist cluster
    python3 benchmarks/mobile_energy_model.py --cpu-w 1.2 --flash-read-uj 4 \
        --radio-nj-per-byte 300
"""

import argparse
import csv
import os

UJ = 1e-6   # microjoule in joules
NJ = 1e-9
PJ = 1e-12


def load_row(csv_path, num_points_label, dist):
    target_n = {"10K": 10000, "100K": 100000, "1M": 1000000, "4M": 4000000}[
        num_points_label
    ]
    with open(csv_path) as f:
        for r in csv.DictReader(f):
            if int(r["num_points"]) == target_n and r["distribution"] == dist:
                d = {k: float(v) for k, v in r.items() if k != "distribution"}
                d["bt_bytes"] = d["bt_bytes_est"]
                return d
    raise SystemExit(f"No row for N={num_points_label} dist={dist} in {csv_path}")


def fmt_j(j):
    if j >= UJ:
        return f"{j/UJ:.3f} uJ"
    if j >= NJ:
        return f"{j/NJ:.2f} nJ"
    return f"{j/PJ:.1f} pJ"


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--csv", default=os.path.join(here, "k2_vs_btree_results.csv"))
    ap.add_argument("--row", default="4M", choices=["10K", "100K", "1M", "4M"])
    ap.add_argument("--dist", default="cluster", choices=["cluster", "uniform"])
    ap.add_argument("--cpu-w", type=float, default=1.5,
                    help="active power of one mobile CPU core, watts (default 1.5)")
    ap.add_argument("--flash-read-uj", type=float, default=5.0,
                    help="energy of one random flash read, microjoules (default 5)")
    ap.add_argument("--radio-nj-per-byte", type=float, default=300.0,
                    help="cellular transmit energy per byte incl. tail, nJ "
                         "(default 300; WiFi is far less, ~10-30)")
    ap.add_argument("--sync-fraction", type=float, default=1.0,
                    help="fraction of the graph transferred on a sync (default 1.0)")
    args = ap.parse_args()

    row = load_row(args.csv, args.row, args.dist)
    n = row["num_points"]
    k2_bytes = row["k2_bytes"]
    bt_bytes = row["bt_bytes"]
    density = bt_bytes / k2_bytes

    # Energy per single point query = active_power * time.
    # J = W * s ; measured times are in ns.
    def cpu_energy(ns):
        return args.cpu_w * ns * 1e-9

    k2_decode_j = cpu_energy(row["k2_rand_read_ns"])
    bt_descent_j = cpu_energy(row["bt_rand_read_ns"])
    flash_read_j = args.flash_read_uj * UJ

    print(f"\nMobile energy model  |  N={args.row}, dist='{args.dist}'")
    print(f"K2={k2_bytes/1e6:.2f} MB  B+tree={bt_bytes/1e6:.2f} MB "
          f"(K2 {density:.1f}x smaller)")
    print(f"CPU {args.cpu_w} W/core, flash read {args.flash_read_uj} uJ, "
          f"radio {args.radio_nj_per_byte} nJ/byte")
    print("=" * 68)

    # --- Regime 1: both resident in RAM ------------------------------------
    print("\n[1] Both structures fit in RAM  (per point query):")
    print(f"    K2 decode      : {fmt_j(k2_decode_j)}")
    print(f"    B+tree descent : {fmt_j(bt_descent_j)}")
    print(f"    -> B+tree uses {k2_decode_j/bt_descent_j:.1f}x LESS energy. "
          f"K2's CPU is pure cost here (your intuition holds).")

    # --- Regime 2: K2 in RAM vs B+tree spilling to flash -------------------
    bt_flash_j = flash_read_j + bt_descent_j
    print("\n[2] K2 fits in RAM, but B+tree is too big and hits flash "
          "(per point query):")
    print(f"    K2 decode (RAM)        : {fmt_j(k2_decode_j)}")
    print(f"    B+tree leaf (flash)    : {fmt_j(bt_flash_j)}")
    ratio2 = bt_flash_j / k2_decode_j
    if ratio2 > 1:
        print(f"    -> K2 uses {ratio2:.1f}x LESS energy: the avoided flash read "
              f"dwarfs the extra decode.")
    else:
        print(f"    -> B+tree still {1/ratio2:.1f}x less; raise --flash-read-uj "
              f"or lower --cpu-w for your device.")

    # --- Regime 3: sync over the radio -------------------------------------
    xfer = args.sync_fraction
    k2_radio_j = k2_bytes * xfer * args.radio_nj_per_byte * NJ
    bt_radio_j = bt_bytes * xfer * args.radio_nj_per_byte * NJ
    print(f"\n[3] Sync {xfer*100:.0f}% of the graph over cellular:")
    print(f"    Send as K2     : {k2_radio_j*1e3:.3f} mJ")
    print(f"    Send as B+tree : {bt_radio_j*1e3:.3f} mJ")
    print(f"    -> K2 uses {bt_radio_j/k2_radio_j:.1f}x LESS radio energy "
          f"(= the {density:.1f}x density, radio dominates).")

    # How many local decodes equal one flash read / one synced byte's radio?
    decodes_per_flash = flash_read_j / k2_decode_j
    print("\nPerspective:")
    print(f"    1 random flash read  = {decodes_per_flash:.0f} K2 decodes of "
          f"energy.")
    print(f"    Radio to send the graph once = "
          f"{bt_radio_j/k2_decode_j:,.0f} K2 decodes (as B+tree) vs "
          f"{k2_radio_j/k2_decode_j:,.0f} (as K2).")

    print("\nVerdict: on mobile the K2-tree SAVES energy when compactness keeps "
          "data\n         in RAM (regime 2) or off the radio (regime 3); it only "
          "COSTS\n         energy when the alternative already fits in RAM "
          "(regime 1).")
    print("=" * 68 + "\n")


if __name__ == "__main__":
    main()
