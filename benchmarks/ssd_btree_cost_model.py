#!/usr/bin/env python3
"""
K2-tree-in-RAM vs B+tree-on-SSD: latency and cost model.

The scan benchmark shows a B+tree beats a K2-tree on raw in-RAM throughput. But
SSD is far cheaper per byte than RAM, so a natural question is: if we put the
(larger) B+tree on cheap SSD instead of the (compact) K2-tree in expensive RAM,
does the K2-tree still make sense -- and by how much does each win?

This tool answers that quantitatively. It combines:
  * measured in-RAM ns/triple for both structures (from k2_vs_btree_results.csv),
  * SSD device characteristics (sequential bandwidth, random-read latency),
  * $/GB for RAM vs SSD,
and reports, per access pattern:
  * latency of K2-in-RAM vs B+tree-on-SSD (and B+tree-in-RAM as a ceiling),
  * how many times one beats the other,
  * the storage cost of holding the same graph each way,
  * a cost-normalized verdict.

Everything is a parameter -- plug in your own hardware/prices.

Usage:
    python3 benchmarks/ssd_btree_cost_model.py                 # default NVMe + SATA
    python3 benchmarks/ssd_btree_cost_model.py --ram-cost 3.5 --ssd-cost 0.06
    python3 benchmarks/ssd_btree_cost_model.py --row 4M --dist cluster
"""

import argparse
import csv
import os

NS_PER_US = 1_000.0
BYTES_PER_GB = 1024 ** 3


# --- device presets --------------------------------------------------------
# seq_bw_GBps  : sustained sequential read bandwidth (GB/s)
# rand_read_us : random 4K read latency at low queue depth (microseconds)
SSD_PRESETS = {
    "nvme": {"seq_bw_GBps": 5.0, "rand_read_us": 15.0, "label": "NVMe SSD"},
    "sata": {"seq_bw_GBps": 0.5, "rand_read_us": 100.0, "label": "SATA SSD"},
}


def load_row(csv_path, num_points_label, dist):
    """Return the measured ns/triple + byte sizes for one (N, distribution)."""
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


def model(row, ssd, disk_bytes_per_triple, ram_cost, ssd_cost):
    """Compute per-pattern latency (ns/op) and storage cost for one scenario."""
    n = row["num_points"]
    k2_bytes = row["k2_bytes"]
    bt_bytes = row["bt_bytes"]

    # SSD transfer time per triple for a streaming scan (bandwidth-bound).
    ssd_seq_ns_per_triple = disk_bytes_per_triple / (ssd["seq_bw_GBps"]) 
    # GB/s -> bytes/ns is (GBps * 1e9 bytes/s) / 1e9 ns/s = GBps bytes/ns.
    # So ns/triple = bytes / GBps.  (units already ns.)

    ssd_rand_ns = ssd["rand_read_us"] * NS_PER_US

    out = {}

    # Sequential scan -------------------------------------------------------
    # K2 in RAM: CPU-bound decode (measured).
    out["seq_k2_ram"] = row["k2_seq_read_ns"]
    # B+tree in RAM: streaming sorted leaves (measured), a ceiling for SSD.
    out["seq_bt_ram"] = row["bt_seq_read_ns"]
    # B+tree on SSD: max of disk bandwidth time and the CPU cost to touch each
    # element (they overlap with prefetch, so the larger dominates).
    out["seq_bt_ssd"] = max(ssd_seq_ns_per_triple, row["bt_seq_read_ns"])

    # Random point lookup ---------------------------------------------------
    out["rand_k2_ram"] = row["k2_rand_read_ns"]
    out["rand_bt_ram"] = row["bt_rand_read_ns"]
    # B+tree on SSD: inner nodes assumed cached in RAM; the leaf is a random
    # SSD read, plus the in-RAM CPU cost of the descent.
    out["rand_bt_ssd"] = ssd_rand_ns + row["bt_rand_read_ns"]

    # Storage cost for holding the whole graph each way ---------------------
    out["cost_k2_ram"] = k2_bytes / BYTES_PER_GB * ram_cost
    out["cost_bt_ssd"] = bt_bytes / BYTES_PER_GB * ssd_cost
    out["cost_bt_ram"] = bt_bytes / BYTES_PER_GB * ram_cost

    out["_n"] = n
    out["_k2_bytes"] = k2_bytes
    out["_bt_bytes"] = bt_bytes
    return out


def fmt_ns(ns):
    if ns >= 1_000_000:
        return f"{ns/1_000_000:.2f} ms"
    if ns >= 1_000:
        return f"{ns/1_000:.2f} us"
    return f"{ns:.2f} ns"


def print_report(row, ssd, m, disk_bytes_per_triple, ram_cost, ssd_cost):
    print("=" * 72)
    print(f"Device: {ssd['label']}  "
          f"(seq {ssd['seq_bw_GBps']} GB/s, rand {ssd['rand_read_us']} us)")
    print(f"Dataset row: N={int(m['_n'])}  "
          f"K2={m['_k2_bytes']/1e6:.2f} MB  B+tree={m['_bt_bytes']/1e6:.2f} MB "
          f"(K2 is {m['_bt_bytes']/m['_k2_bytes']:.1f}x smaller)")
    print(f"Prices: RAM ${ram_cost}/GB, SSD ${ssd_cost}/GB "
          f"(SSD {ram_cost/ssd_cost:.0f}x cheaper per byte)")
    print(f"Disk B+tree entry size: {disk_bytes_per_triple} bytes/triple")
    print("-" * 72)

    # Latency table
    print("\nLATENCY per operation (lower = better):\n")
    dev_short = ssd["label"].split()[0]
    print(f"  {'pattern':<18}{'K2 in RAM':>14}   {'B+tree on '+dev_short:>16}   {'winner':<18}")
    for name, k2k, ssdk in [
        ("sequential scan", "seq_k2_ram", "seq_bt_ssd"),
        ("random lookup", "rand_k2_ram", "rand_bt_ssd"),
    ]:
        k2v, ssdv = m[k2k], m[ssdk]
        if ssdv < k2v:
            verdict = f"SSD B+tree {k2v/ssdv:.1f}x"
        else:
            verdict = f"K2 RAM {ssdv/k2v:.1f}x"
        print(f"  {name:<18}{fmt_ns(k2v):>14}   {fmt_ns(ssdv):>16}   {verdict:<18}")

    # Cost table
    print("\nSTORAGE COST for the whole graph:\n")
    print(f"  K2-tree in RAM      : ${m['cost_k2_ram']:.4f}")
    print(f"  B+tree on SSD       : ${m['cost_bt_ssd']:.4f}")
    print(f"  B+tree in RAM       : ${m['cost_bt_ram']:.4f}")
    cost_ratio = m["cost_k2_ram"] / m["cost_bt_ssd"]
    print(f"\n  K2-in-RAM costs {cost_ratio:.2f}x a B+tree-on-SSD "
          f"({'more' if cost_ratio > 1 else 'less'} expensive).")
    print(f"  K2-in-RAM costs {m['cost_bt_ram']/m['cost_k2_ram']:.1f}x LESS "
          f"than the same graph as a B+tree in RAM.")

    # Cost-normalized verdict (random lookup, the SPARQL-relevant pattern)
    print("\nVERDICT (random lookup = the dominant SPARQL BGP pattern):")
    speed = m["rand_bt_ssd"] / m["rand_k2_ram"]
    perf_per_dollar = speed / cost_ratio
    print(f"  K2-in-RAM is {speed:.1f}x faster per random lookup, "
          f"at {cost_ratio:.2f}x the storage cost")
    print(f"  => {perf_per_dollar:.1f}x better latency-per-dollar for point queries.")
    print("=" * 72 + "\n")


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", default=os.path.join(here, "k2_vs_btree_results.csv"))
    ap.add_argument("--row", default="4M", choices=["10K", "100K", "1M", "4M"],
                    help="which dataset size to model (default 4M)")
    ap.add_argument("--dist", default="cluster", choices=["cluster", "uniform"],
                    help="RDF-realistic 'cluster' or worst-case 'uniform'")
    ap.add_argument("--devices", nargs="+", default=["nvme", "sata"],
                    choices=list(SSD_PRESETS))
    ap.add_argument("--disk-bytes-per-triple", type=int, default=16,
                    help="on-disk B+tree entry size (2x u64 = 16; 2x u32 = 8)")
    ap.add_argument("--ram-cost", type=float, default=4.0, help="$/GB for RAM")
    ap.add_argument("--ssd-cost", type=float, default=0.08, help="$/GB for SSD")
    args = ap.parse_args()

    row = load_row(args.csv, args.row, args.dist)
    print(f"\nModelling N={args.row}, distribution='{args.dist}' "
          f"from {os.path.relpath(args.csv, here)}\n")
    for dev in args.devices:
        ssd = SSD_PRESETS[dev]
        m = model(row, ssd, args.disk_bytes_per_triple, args.ram_cost, args.ssd_cost)
        print_report(row, ssd, m, args.disk_bytes_per_triple,
                     args.ram_cost, args.ssd_cost)


if __name__ == "__main__":
    main()
