# Where K2-trees win: the best use case for RDFCacheK2

The [scan benchmark](K2_VS_BTREE_ANALYSIS.md) is blunt: a B+tree beats a
K2-tree on **raw per-operation throughput** for every access pattern — 52–1280×
on sequential scans, 4–23× on point lookups, 4–34× on inserts. No amount of
tuning flips that, because a K2-tree decodes each point through bit-level tree
traversal while a B+tree streams contiguous sorted memory.

So the question isn't "how do we make K2-trees faster than B-trees?" — it's
**"what is the K2-tree the *right* structure for?"** This doc answers that, and
it's the reason RDFCacheK2 is built on K2-trees rather than B-trees.

---

## 1. The one number that changes everything: 46–48× less memory

On clustered, RDF-realistic data the K2-tree stores the same graph in **46–48×
fewer bytes** than a B+tree, at every scale (4M triples: 1.46 MB vs 70 MB). That
is not a footnote — it is the entire value proposition.

A cache's job is to keep hot data **in RAM** and avoid touching the backing
store. The binding constraint is almost never CPU; it's **how much of the graph
fits in the memory budget**. A structure that is 48× denser gives you 48× more
resident graph per byte, which means:

- **48× higher effective cache capacity** for the same RAM.
- **Far fewer cache misses** → far fewer round-trips to the disk-backed triple
  store.

And a single disk/backing-store miss costs **microseconds to milliseconds** —
i.e. **1,000–100,000×** a K2-tree's ~40 ns/point decode. The moment compactness
turns one backing-store miss into a cache hit, it has repaid the entire scan-speed
penalty thousands of times over.

> **The correct metric for a cache is throughput *under a fixed memory budget*,
> not throughput in isolation.** By that metric the K2-tree wins precisely when
> the working set doesn't fit in RAM as B+trees — which is the whole reason the
> cache exists.

This is why the comparison should always be **speed-per-byte**, not speed. Divide
any timing column in the benchmark by its bytes column: the K2-tree's 48× density
advantage dominates its ~50× (clustered) scan disadvantage — they roughly cancel
for scans, and the K2-tree pulls *ahead* for the queries the system actually runs
(point and band lookups, below).

---

## 2. The operations K2-trees are actually good at

The benchmark's "sequential full scan" is the K2-tree's **worst** case and is
*not* what a SPARQL BGP engine mostly does. The real workload is triple-pattern
matching, and there the K2-tree's structure is a natural fit:

### a) Point / membership queries — `(s, p, o)` bound patterns
`has(s, o)` is a single tree descent. In the benchmark the B+tree lead on random
reads **shrinks with scale** (23× at 10K → 4× at 4M) because B+tree lookups start
missing cache while the compact K2-tree stays resident. Extrapolated to a
billion-triple graph, the compact structure that still fits in cache is the one
that wins point queries.

### b) Band scans — the core of BGP matching
Patterns like `(s, p, ?o)` (subject bound) or `(?s, p, o)` (object bound) map to a
**single row or column** of the predicate matrix. `BandScanner` walks only that
band, touching just the relevant sub-tree — not the whole predicate. This is the
dominant access pattern in real queries, and it never pays the full-scan cost.

### c) Bidirectional adjacency from **one** structure
A K2-tree traverses **both** `subject → objects` (row) and `object → subjects`
(column) from the same compact tree. A B+tree indexes one key order; to serve
both directions you need **two** indexes (e.g. SPO *and* OPS), doubling the
already-larger footprint. So the honest memory comparison for a system that must
answer patterns in both directions is K2 vs **2× B+tree** — pushing the density
advantage past ~90×.

### d) Live updates
K2TreeMixed supports in-place `insert`/`remove`, so the compact structure is a
**dynamic cache**, not a frozen index. You get compression *and* mutability.

---

## 3. The operations to keep away from K2-trees

Be deliberate — don't force the K2-tree to do what it's bad at:

| Access pattern | Verdict | Do instead |
|---|---|---|
| Full sequential scan of a whole predicate | K2's worst case (52–1280× slower) | Materialize to a flat/columnar layout, or use the **FIC** (below) |
| Bulk sorted export / dump | Slow | Stream once into a sorted array / B+tree |
| Tiny, hot, frequently-scanned predicate | Compression buys little, scan cost hurts | **FIC** — direct maps |
| Sparse, uniform-random predicate | Barely compresses (only 1.2–1.6× smaller) | FIC, or don't cache as K2 at all |

---

## 4. How this maps onto RDFCacheK2's existing design

The architecture already encodes this reasoning — it's a **two-tier cache** that
uses each structure where it's strongest:

- **K2-tree tier (the compact resident store).** One dynamic K2-tree per
  predicate, kept in RAM under a memory budget with **LRU / frequency eviction**
  (`core/replacement/`). This is the long tail of predicates: compactness
  maximizes how many stay resident, maximizing hit rate. This is the tier that
  earns the 48× density win.
- **Fully Indexed Cache tier (FIC, `core/fic/`).** Small predicates are
  materialized into direct `subject → objects` / `object → subjects` maps —
  trading space (cheap, because they're small) for raw lookup/scan speed. This is
  exactly the "use a fast uncompressed layout for the hot, small, scan-heavy
  predicates" rule from §3.

The design guidance that falls out of the benchmark:

1. **Cache dense/clustered predicates as K2-trees** — they compress 46–48× and
   dominate the density metric. This is where the system gets its capacity win.
2. **Promote small / hot / scan-heavy predicates into the FIC** — where scan
   speed matters and their tiny size makes uncompressed maps affordable.
3. **Don't cache sparse uniform predicates as K2-trees** — 1.2–1.6× compression
   isn't worth the decode cost; FIC or bypass.
4. **Size the memory budget by *resident triples*, not bytes** — the K2-tree's
   density is the multiplier on effective cache size, which is the lever on hit
   rate and thus end-to-end latency.

---

## 5. One-line summary

> **Use the K2-tree as the compact, dynamic, resident store for the bulk of a
> large RDF graph so that far more of it fits in RAM. It loses every isolated
> throughput micro-benchmark to a B+tree, but wins the only contest a cache
> actually runs: how much hot graph you can keep in memory — turning
> disk-round-trip misses into in-memory hits that repay its per-point cost
> thousands of times over. Reserve flat/FIC layouts for the small, hot,
> scan-heavy predicates where compression doesn't pay.**
