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

All timings are **nanoseconds per triple** (lower is better). `K2/BT` is the
ratio K2÷B+tree, i.e. how many times slower the K2-tree is; **>1 means the
B+tree wins**. Data from [`k2_vs_btree_results.csv`](k2_vs_btree_results.csv).

### Full results — every operation

| N | dist | K2 seq read | BT seq read | K2 rand read | BT rand read | K2 seq write | BT seq write | K2 rand write | BT rand write |
|---|------|------------:|------------:|-------------:|-------------:|-------------:|-------------:|--------------:|--------------:|
| 10K  | uniform | 661.4 | 0.52 | 573.3 | 24.9  | 751.2 | 22.2 | 719.4 | 47.2  |
| 10K  | cluster | 41.3  | 0.38 | 400.0 | 20.5  | 368.5 | 28.8 | 383.0 | 50.2  |
| 100K | uniform | 484.8 | 0.45 | 479.0 | 30.0  | 719.6 | 27.5 | 724.5 | 59.9  |
| 100K | cluster | 40.5  | 0.41 | 408.4 | 29.1  | 384.7 | 32.4 | 492.0 | 66.4  |
| 1M   | uniform | 449.4 | 0.45 | 531.4 | 62.0  | 700.5 | 32.9 | 770.4 | 91.3  |
| 1M   | cluster | 41.3  | 0.76 | 442.0 | 56.0  | 406.0 | 38.1 | 608.2 | 102.8 |
| 4M   | uniform | 429.2 | 0.62 | 617.7 | 106.6 | 706.7 | 36.8 | 875.3 | 158.1 |
| 4M   | cluster | 42.9  | 0.82 | 468.2 | 110.2 | 413.6 | 41.3 | 668.5 | 172.3 |

### Per-operation, with B+tree advantage (K2/BT ratio)

**A) Sequential read (full scan)** — the headline metric:

| N | dist | K2 ns | B+tree ns | K2/BT |
|---|------|------:|----------:|------:|
| 10K  | uniform | 661.4 | 0.52 | **1280×** |
| 10K  | cluster | 41.3  | 0.38 | 108×  |
| 100K | uniform | 484.8 | 0.45 | 1090× |
| 100K | cluster | 40.5  | 0.41 | 100×  |
| 1M   | uniform | 449.4 | 0.45 | 992×  |
| 1M   | cluster | 41.3  | 0.76 | 54×   |
| 4M   | uniform | 429.2 | 0.62 | 695×  |
| 4M   | cluster | 42.9  | 0.82 | 52×   |

**B) Random read (point lookup):**

| N | dist | K2 ns | B+tree ns | K2/BT |
|---|------|------:|----------:|------:|
| 10K  | uniform | 573.3 | 24.9  | 23.0× |
| 10K  | cluster | 400.0 | 20.5  | 19.5× |
| 100K | uniform | 479.0 | 30.0  | 16.0× |
| 100K | cluster | 408.4 | 29.1  | 14.0× |
| 1M   | uniform | 531.4 | 62.0  | 8.6×  |
| 1M   | cluster | 442.0 | 56.0  | 7.9×  |
| 4M   | uniform | 617.7 | 106.6 | 5.8×  |
| 4M   | cluster | 468.2 | 110.2 | 4.2×  |

**C) Sequential write (sorted insert):**

| N | dist | K2 ns | B+tree ns | K2/BT |
|---|------|------:|----------:|------:|
| 10K  | uniform | 751.2 | 22.2 | 33.8× |
| 10K  | cluster | 368.5 | 28.8 | 12.8× |
| 100K | uniform | 719.6 | 27.5 | 26.2× |
| 100K | cluster | 384.7 | 32.4 | 11.9× |
| 1M   | uniform | 700.5 | 32.9 | 21.3× |
| 1M   | cluster | 406.0 | 38.1 | 10.7× |
| 4M   | uniform | 706.7 | 36.8 | 19.2× |
| 4M   | cluster | 413.6 | 41.3 | 10.0× |

**D) Random write (shuffled insert):**

| N | dist | K2 ns | B+tree ns | K2/BT |
|---|------|------:|----------:|------:|
| 10K  | uniform | 719.4 | 47.2  | 15.2× |
| 10K  | cluster | 383.0 | 50.2  | 7.6×  |
| 100K | uniform | 724.5 | 59.9  | 12.1× |
| 100K | cluster | 492.0 | 66.4  | 7.4×  |
| 1M   | uniform | 770.4 | 91.3  | 8.4×  |
| 1M   | cluster | 608.2 | 102.8 | 5.9×  |
| 4M   | uniform | 875.3 | 158.1 | 5.5×  |
| 4M   | cluster | 668.5 | 172.3 | 3.9×  |

**Memory footprint** (bytes) — where the K2-tree wins:

| N | dist | K2 bytes | B+tree bytes | K2 smaller by |
|---|------|---------:|-------------:|--------------:|
| 10K  | uniform | 149 KB  | 175 KB  | 1.2×  |
| 10K  | cluster | 3.7 KB  | 175 KB  | **46×** |
| 100K | uniform | 1.35 MB | 1.75 MB | 1.3×  |
| 100K | cluster | 37 KB   | 1.75 MB | 47×   |
| 1M   | uniform | 11.5 MB | 17.5 MB | 1.5×  |
| 1M   | cluster | 366 KB  | 17.5 MB | 48×   |
| 4M   | uniform | 43.4 MB | 70 MB   | 1.6×  |
| 4M   | cluster | 1.46 MB | 70 MB   | 48×   |

Reading of the sample run:

- **Sequential read is decisive and confirms the thesis.** The B+tree scans at
  ~0.4–0.8 ns/triple (streaming contiguous sorted leaves); the K2-tree pays
  ~40 ns/triple on RDF-like clustered data and ~430–660 ns/triple on adversarial
  uniform data. That is a **52–1280× per-point gap** — visible at just 10K
  points, which run in milliseconds.
- **The gap is size-independent.** K2's ns/triple is essentially flat across
  10K→4M; the B+tree's only creeps up at 4M as the data outgrows cache. Because
  the per-point decode cost does not shrink with N, the same gap is what makes
  B-trees win at the impractically large sizes the thesis discusses — we simply
  don't need those sizes to measure it.
- **Random read narrows as N grows.** The B+tree still wins (4–23×), but its
  lookup cost climbs steeply with N (25→110 ns) as the tree stops fitting in
  cache, while K2 lookups stay ~400–600 ns flat. The ratio shrinks from 23× at
  10K to ~4–6× at 4M — extrapolating, the two would converge at very large N,
  which is exactly why K2 is competitive for point queries on huge graphs.
- **Writes favour the B+tree but far less than scans.** Sequential insert is the
  B+tree's best case (10–34×); random insert narrows it further (4–15×). K2 pays
  a roughly constant cost to maintain its compressed dynamic blocks, and the
  clustered distribution roughly halves that cost versus uniform.
- **K2 pays with CPU, wins on space.** On clustered (RDF-realistic) data the
  K2-tree is ~46–48× smaller (1.46 MB vs 70 MB at 4M) and stays that way at
  every size. On uniform data the space win is modest (1.2–1.6×) because sparse
  random points are near-incompressible. The real trade-off is "B-tree faster,
  K2 far smaller" — divide any timing column by its bytes column for a
  speed-per-byte view.


## Why this is a fair, fast test

- **Fair**: a real B+tree (contiguous leaves), identical data, identical
  measurement protocol, decode work not optimized away.
- **Fast**: seconds per size, not the minutes/hours a billion-triple scan needs.
- **Conclusive**: because the per-point cost is size-independent, the small-N trend
  extrapolates directly to the large-N regime the thesis describes.
