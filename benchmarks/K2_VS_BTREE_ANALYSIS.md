# K2-tree vs B+tree: scanning RDF triples

This experiment reproduces, at a **small and fast** scale, the thesis observation
that B-trees scan sequential data faster than K2-trees — without needing the
impractically large datasets where the effect only becomes obvious in absolute
wall-clock time.

Source: [`benchmarks/k2_vs_btree_scan_benchmark.cpp`](k2_vs_btree_scan_benchmark.cpp)
B+tree baseline: [tlx](https://github.com/tlx/tlx) `btree_set` (a real, cache-friendly
B+tree with linked contiguous leaves), vendored header-only under `third_party/tlx/`.

## The core idea: measure ns/triple, not wall-clock at one huge N

A K2-tree decodes every reported point through a bit-level tree traversal
(CPU-bound work per point). A B+tree leaf scan is essentially a streaming read of
contiguous, sorted memory. That **per-point cost gap is size-independent**: it is
present at 10K points and at 10 billion points. At large N it dominates total
runtime, which is why the thesis sees B-trees win sequential scans there.

Instead of chasing that huge N, we:

1. Report throughput as **nanoseconds per triple**.
2. **Sweep N** over `{10K, 100K, 1M, 4M}` (each builds in seconds).
3. Look at the **trend**: if K2's ns/triple for sequential scan sits consistently
   above the B+tree's and stays roughly flat, that per-point penalty is exactly
   the thing that makes B-trees win at scale. The small-scale trend *is* the
   large-scale argument.

## What is measured

Four operations, each K2-tree vs B+tree, reported in ns/triple:

| Experiment | Operation | K2-tree | B+tree | Expectation |
|-----------|-----------|---------|--------|-------------|
| A | **Sequential read** (full scan) | `FullScanner` | in-order leaf iteration | **B+tree faster** — the headline result |
| B | **Random read** (point lookup) | `has(s,o)` | `find` | Competitive; K2 can win when it stays cache-resident |
| C | **Sequential write** (sorted insert) | `insert` sorted | `insert` sorted | B+tree strong (append to rightmost leaf) |
| D | **Random write** (shuffled insert) | `insert` shuffled | `insert` shuffled | Both pay rebalancing; shows dynamic cost |

Each is run over **two data distributions** to bracket K2's honest range:

- **uniform** — sparse uniformly-random points → K2's **worst** case (max decode
  overhead per point).
- **cluster** — dense 17×17 blocks → K2's **best** case, and the RDF-realistic one
  (real graphs are clustered, not uniform).

The benchmark also records **in-memory size** for both structures, because the
whole point of K2-trees is compactness. The interesting derived metric is
*scan-speed per byte*: B+tree scans faster, but K2 stores the same graph in far
fewer bytes.

## Rigor (cheap, keeps results honest)

- Both structures receive the **same** generated point set (fixed seed).
- **Median of 5 repetitions** per data point, after the structures are warm.
- A running XOR checksum of scanned/looked-up values is accumulated into a
  `volatile` sink so the optimizer cannot elide the scan.
- Release build (`-O3`, project default), single-threaded.
- Output is CSV, matching the other benchmarks in this directory.

## Running it

Two ways to build:

**A) Standalone (recommended in this environment)** — compiles only what the
benchmark needs (K2-tree sources + the C k2-tree library), avoiding protobuf:

```bash
./fetch_deps.sh                       # once: pulls lib/c-k2tree-dyn
mkdir -p build && cd build && cmake .. \
  && make k2dyn_custom_mem RDFCacheK2_Memory   # build the two static libs
cd .. && ./benchmarks/build_k2_vs_btree.sh      # produces build/k2_vs_btree_scan_benchmark
```

**B) Via CMake** (when the full project builds in its intended environment):
the target `k2_vs_btree_scan_benchmark` is registered in `CMakeLists.txt`.

Then run:

```bash
./build/k2_vs_btree_scan_benchmark                     # default sweep, writes k2_vs_btree_results.csv
./build/k2_vs_btree_scan_benchmark out.csv             # custom output file
./build/k2_vs_btree_scan_benchmark out.csv 50000 500000 2000000   # custom sizes
```

CSV columns:

```
distribution,num_points,
k2_seq_read_ns,bt_seq_read_ns,
k2_rand_read_ns,bt_rand_read_ns,
k2_seq_write_ns,bt_seq_write_ns,
k2_rand_write_ns,bt_rand_write_ns,
k2_bytes,bt_bytes_est
```

## Sample results (Apple Silicon, `-O3`, median of 5)

Sequential-read throughput (ns per triple) — the headline metric:

| N | dist | K2 seq read | B+tree seq read | K2 bytes | B+tree bytes |
|---|------|-------------|-----------------|----------|--------------|
| 10K  | uniform | 661 | 0.52 | 149 KB | 175 KB |
| 10K  | cluster | 41  | 0.38 | 3.7 KB | 175 KB |
| 100K | uniform | 485 | 0.45 | 1.3 MB | 1.75 MB |
| 100K | cluster | 41  | 0.41 | 37 KB  | 1.75 MB |
| 1M   | uniform | 449 | 0.45 | 11.5 MB| 17.5 MB |
| 1M   | cluster | 41  | 0.76 | 366 KB | 17.5 MB |
| 4M   | uniform | 429 | 0.62 | 43.4 MB| 70 MB |
| 4M   | cluster | 43  | 0.82 | 1.46 MB| 70 MB |

Reading of the sample run:

- **Sequential read is decisive and confirms the thesis.** The B+tree scans at
  ~0.4–0.8 ns/triple (streaming contiguous sorted leaves); the K2-tree pays
  ~40 ns/triple on RDF-like clustered data and ~430–660 ns/triple on adversarial
  uniform data. That is a **100–1000× per-point gap** — visible at just 10K
  points, which run in milliseconds.
- **The gap is size-independent.** K2's ns/triple is essentially flat across
  10K→4M; the B+tree's only creeps up at 4M as the data outgrows cache. Because
  the per-point decode cost does not shrink with N, the same gap is what makes
  B-trees win at the impractically large sizes the thesis discusses — we simply
  don't need those sizes to measure it.
- **K2 pays with CPU, wins on space.** On clustered (RDF-realistic) data the
  K2-tree is ~48× smaller (1.46 MB vs 70 MB at 4M). The real trade-off is
  "B-tree faster scan vs K2 far smaller footprint" — divide scan time by bytes
  for a speed-per-byte view.
- **Random reads/writes** narrow but keep the B+tree ahead at these
  cache-resident sizes; those columns are in the CSV for completeness.


## Why this is a fair, fast test

- **Fair**: a real B+tree (contiguous leaves), identical data, identical
  measurement protocol, decode work not optimized away.
- **Fast**: seconds per size, not the minutes/hours a billion-triple scan needs.
- **Conclusive**: because the per-point cost is size-independent, the small-N trend
  extrapolates directly to the large-N regime the thesis describes.
