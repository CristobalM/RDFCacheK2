# Does the K2-tree still make sense when B+trees can live on cheap SSD?

A fair challenge to [the K2-tree's case](K2TREE_BEST_USE_CASE.md): its whole
advantage is *density in RAM*, but **SSD is ~50–60× cheaper per byte than RAM**.
So why not just keep a (larger) B+tree on cheap SSD instead of a compact K2-tree
in expensive RAM? For some operations the SSD B+tree even *wins on speed*.

This is quantifiable. The model in
[`ssd_btree_cost_model.py`](ssd_btree_cost_model.py) combines our **measured**
in-RAM ns/triple (from `k2_vs_btree_results.csv`) with SSD device specs and
$/GB prices, and reports, per access pattern, who wins and **by how much** — in
both latency and cost.

```bash
python3 benchmarks/ssd_btree_cost_model.py --row 4M --dist cluster
python3 benchmarks/ssd_btree_cost_model.py --ram-cost 3.5 --ssd-cost 0.06 --dist uniform
```

## The model (all parameters overridable)

- **Sequential scan, B+tree on SSD**: bandwidth-bound. `bytes_per_triple ÷
  seq_bandwidth`, floored by the CPU cost to touch each element.
- **Random lookup, B+tree on SSD**: inner nodes assumed cached in RAM; the leaf
  is one random SSD read (low-queue-depth latency) plus the in-RAM descent cost.
- **K2-tree**: served entirely from RAM at the measured ns/triple.
- **Storage cost**: `size × $/GB` for each placement.

Defaults: NVMe (5 GB/s seq, 15 µs random) and SATA (0.5 GB/s, 100 µs); RAM
\$4/GB, SSD \$0.08/GB; 16 bytes per on-disk triple. These are deliberately
*generous to the SSD B+tree* (QD1 latency, all inner nodes cached, perfect
sequential prefetch).

## Results — 4M triples, clustered (RDF-realistic) data

| | K2-tree in RAM | B+tree on **NVMe** | Winner | B+tree on **SATA** | Winner |
|---|---|---|---|---|---|
| **Sequential scan** | 42.9 ns | 3.2 ns | **SSD B+tree 13×** | 32 ns | **SSD B+tree 1.3×** |
| **Random lookup** | 468 ns | 15.1 µs | **K2 RAM 32×** | 100 µs | **K2 RAM 214×** |
| **Graph storage cost** | \$0.0054 | \$0.0052 | ≈ equal | \$0.0052 | ≈ equal |

Two things jump out:

1. **The user's intuition is correct for scans.** On a fast NVMe SSD, a B+tree
   streams a full predicate ~13× *faster* than the K2-tree decodes it in RAM —
   and does it on storage that's ~50× cheaper. For pure sequential-scan
   workloads, the SSD B+tree wins on **both** axes. The K2-tree does not make
   sense there.

2. **But random access flips completely — and that's what SPARQL does.** A point
   lookup hits **one random SSD read**: ~15 µs on NVMe, ~100 µs on SATA. The
   K2-tree answers the same query from RAM in ~0.47 µs. That's **32× (NVMe) to
   214× (SATA) faster**. SSD random latency (microseconds) is ~1000× RAM
   (nanoseconds), and no amount of B+tree cleverness closes a gap that lives in
   the physics of the device.

## The punchline: compression makes K2-in-RAM cost like SSD, perform like RAM

The decisive number is the **storage cost row: essentially equal** (\$0.0054 vs
\$0.0052, a 1.04× difference). That is not a coincidence:

```
K2 density advantage (48×)  ≈  RAM/SSD price ratio (50×)
```

Because the K2-tree is ~48× smaller and RAM is ~50× dearer, **holding the graph
as a K2-tree in RAM costs about the same as holding it as a B+tree on SSD** — yet
you get RAM-speed random access. Normalizing latency by cost for the
SPARQL-dominant random-lookup pattern:

- **NVMe:** K2-in-RAM = **31× better latency-per-dollar** for point queries.
- **SATA:** K2-in-RAM = **205× better latency-per-dollar**.

The K2-tree occupies a spot in the memory hierarchy that neither alternative can:
**SSD-like cost with RAM-like random latency.** A B+tree in RAM would match the
latency but cost ~48× more (\$0.26 vs \$0.0054 here); a B+tree on SSD matches the
cost but is 32–214× slower on the queries that matter.

## The honest boundary: it only works on compressible data

Run the same model on **uniform** (sparse, near-incompressible) 4M data and the
economics invert:

| | K2 in RAM | B+tree on NVMe | |
|---|---|---|---|
| Sequential scan | 429 ns | 3.2 ns | SSD B+tree **134×** |
| Random lookup | 618 ns | 15.1 µs | K2 RAM 24× |
| **Graph storage cost** | **\$0.162** | **\$0.0052** | K2 **31× more** |
| **Latency-per-dollar (point query)** | | | **0.8× — K2 *loses*** |

Uniform data compresses only ~1.6×, so the "compression ≈ price ratio"
cancellation disappears: K2-in-RAM now costs **31× more** than the SSD B+tree and
is only 24× faster on random reads — a net **0.8×**, i.e. slightly *worse* per
dollar. For sequential scans it's a rout (134× slower).

## When does the K2-tree still make sense? A decision rule

| Workload | Data | Verdict |
|---|---|---|
| Random / point / band queries (SPARQL BGP) | compressible (clustered) | **K2-tree in RAM** — 32–214× better latency-per-dollar |
| Full sequential scans / bulk export | any | **B+tree on SSD** — faster *and* cheaper |
| Any pattern | sparse / uniform / incompressible | **B+tree on SSD** (or FIC) — K2 loses its cost edge |
| Latency-critical, budget-unbounded | any | B+tree in RAM (fastest, ~48× the cost) |

So the answer to "does it still make sense to use K2-trees at all?" is a
**qualified yes**:

> **Yes — for random/point/band-query workloads over compressible RDF graphs,
> which is exactly what a SPARQL BGP cache serves. There, the K2-tree's
> compression makes it cost like SSD while performing like RAM, beating a
> B+tree-on-SSD by 1–2 orders of magnitude in latency-per-dollar. It stops making
> sense the moment the workload is scan-dominated or the data is incompressible —
> and RDFCacheK2 already handles those cases by routing full scans and small hot
> predicates to flat/FIC layouts.**

This is also why the design is a *cache*, not a *store*: use the K2-tree in RAM
for the hot, compressible, randomly-queried working set, and leave cold bulk data
on the SSD-backed B+tree store behind it.

## Caveats

- The SSD model assumes low-queue-depth random reads and fully cached inner
  nodes — **optimistic for the B+tree**. Real point-query workloads with poor
  locality would be worse for SSD, widening K2's random-access lead.
- Batched/high-QD scans and OS page-cache warmth can improve SSD numbers; plug
  your measured device figures into the script (`--` flags) to re-run.
- "Cost" here is raw \$/GB of media only; it ignores that RAM also needs the graph
  *loaded* and that SSD adds no persistence cost — both second-order versus the
  ~50× price gap the argument turns on.
