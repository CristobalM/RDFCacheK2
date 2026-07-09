# Top 10 applications of the K2-tree, ranked by value

This ranks concrete applications of the K2-tree (a compressed, dynamic sparse
binary matrix / graph) from **most to least value**, using a transparent rubric
grounded in the measured trade-offs from the other docs in this directory:

- [scan benchmark](K2_VS_BTREE_ANALYSIS.md) — the raw speed/space numbers
- [best use case](K2TREE_BEST_USE_CASE.md) — why compactness is the lever
- [vs SSD B+tree](K2TREE_VS_SSD_BTREE.md) — the cost/latency crossover
- [beyond RDF](K2TREE_BEYOND_RDF.md) — the domain catalogue
- [mobile energy](K2TREE_BEYOND_RDF.md#2-the-mobile-question) — the battery model

## Scoring rubric

Each application is scored 1–5 on five dimensions, then weighted. The weights
reflect what our benchmarks proved actually decides the outcome: **query pattern
and bottleneck relief matter most; raw domain size matters least.**

| Dimension | Weight | Question |
|---|---|---|
| **Query fit** | 0.25 | Is the workload point / neighbour / range (good) vs full-scan (bad)? |
| **Bottleneck relief** | 0.25 | Does compactness relieve the *real* bottleneck (RAM / I/O / radio / "fits at all")? |
| **Compression fit** | 0.20 | Is the data clustered/compressible in practice (~48×) vs uniform (~1.6×)? |
| **Bidir. + dynamism** | 0.15 | Does it need both directions from one structure, and live updates? |
| **Impact / scale** | 0.15 | How large and important is the domain? |

`value = 0.25·query + 0.25·bottleneck + 0.20·compression + 0.15·bidir + 0.15·impact`

## The ranking

| # | Application | Query | Bottl. | Compr. | Bidir | Impact | **Value** |
|---|---|:-:|:-:|:-:|:-:|:-:|:-:|
| 1 | **Web / social graph adjacency** | 5 | 5 | 5 | 4 | 5 | **4.85** |
| 2 | **Recommender user×item matrices** | 5 | 4 | 4 | 5 | 5 | **4.55** |
| 3 | **Network-security host×host flows** | 5 | 5 | 4 | 4 | 4 | **4.50** |
| 4 | **RDF / SPARQL triple caching** (this project) | 5 | 5 | 4 | 5 | 3 | **4.50** |
| 5 | **Mobile / edge on-device graphs** | 4 | 5 | 4 | 3 | 3 | **3.95** |
| 6 | **Geospatial raster / occupancy** (compressed quadtree) | 4 | 4 | 5 | 2 | 4 | **3.90** |
| 7 | **Bioinformatics contact / interaction matrices** | 4 | 4 | 4 | 3 | 3 | **3.70** |
| 8 | **Bitmap / inverted-index compression** | 3 | 3 | 3 | 3 | 4 | **3.15** |
| 9 | **Spatial game / simulation occupancy grids** | 3 | 2 | 3 | 1 | 3 | **2.45** |
| 10 | **Binary image / mask storage** | 2 | 2 | 3 | 1 | 3 | **2.20** |

---

## Why each lands where it does

### 1. Web / social graph adjacency — 4.85
**The canonical fit and the highest value.** Power-law graphs are extremely
clustered (best-in-class compression), the dominant query is neighbour lookup
(followers/following, "is there an edge?"), the graphs are enormous and RAM-bound,
and you need both directions. Every dimension maxes out.
*Con:* full-graph analytics (PageRank-style iterate-everything) should use a
different layout — but that's a batch job, not the serving path.

### 2. Recommender user×item matrices — 4.55
Sparse, popularity-clustered, and inherently **bidirectional** (a user's items and
an item's users are both first-class). Massive commercial impact; the serving path
is exactly point/neighbour queries.
*Con:* embeddings/ANN have displaced adjacency for *ranking*; K2 shines for the
exact-interaction retrieval and candidate-generation layer.

### 3. Network-security host×host flows — 4.50
Telemetry is huge, sparse, subnet-clustered, and real-time — the bottleneck
(ingest + resident history) is precisely what compactness relieves. Queries are
"did A talk to B?" and "who did A talk to?".
*Con:* time-windowing adds a dimension the 2D matrix doesn't model natively;
usually handled with per-window trees.

### 4. RDF / SPARQL triple caching — 4.50
The reference implementation. Strongest on **bidirectionality + dynamism** (S→O
*and* O→S from one dynamic tree) and on bottleneck relief (cache capacity under a
memory budget). Ranked just below #3 only because the RDF market is smaller than
web-graph / security scale, not because the fit is weaker.
*Con:* narrower ecosystem; needs the term↔ID mapping layer.

### 5. Mobile / edge on-device graphs — 3.95
Not a domain but a **deployment mode**, and a uniquely valuable one: on a phone,
compactness converts µJ-scale flash reads and radio bytes into nJ-scale decodes,
so it *saves* battery despite more CPU (see the energy model). Offline maps,
private on-device knowledge/assistant graphs, local social/contact graphs.
*Con:* only wins when the alternative would spill to flash or hit the radio; for
data that already fits in RAM uncompressed it burns battery for nothing.

### 6. Geospatial raster / occupancy — 3.90
The K2-tree literally *is* a compressed quadtree, so spatial clustering gives
top-tier compression and range queries are native. Slightly lower because it's
usually **not bidirectional** (occupancy, not a directed relation) and some
workloads scan regions.
*Con:* heavy raster analytics scan all cells — use a tiled/flat layout there.

### 7. Bioinformatics contact / interaction matrices — 3.70
Hi-C genomic contact maps and protein-interaction networks are sparse 2D with
strong locality; region/point queries fit well.
*Con:* a lot of genomics is **whole-matrix analytics** (normalization, clustering)
= scans, the K2-tree's weak spot; value concentrates in the interactive-query
layer.

### 8. Bitmap / inverted-index compression — 3.15
term×document is a natural sparse binary matrix, but here the K2-tree **competes
with Roaring bitmaps**, which are excellent and scan-friendly. K2 wins only when
2D locality and bidirectional (term↔doc) access matter more than fast boolean
AND/OR scans.
*Con:* boolean set operations are scans — Roaring usually beats K2 on the core IR
operation.

### 9. Spatial game / simulation occupancy grids — 2.45
Compact and range-friendly in principle, but game/sim state is often small enough
to hold uncompressed in RAM, and hot inner loops (collision, stepping) favour a
flat array's raw speed over decode overhead.
*Con:* the bottleneck is usually latency-per-tick, not space — the opposite of
where K2 wins.

### 10. Binary image / mask storage — 2.20
Great compression on clustered masks, but most computer-vision operations
(convolutions, morphology, labeling) **scan every pixel** — the single worst
pattern for a K2-tree — and there's no bidirectional-graph value.
*Con:* purpose-built image codecs and flat bitmaps beat it for nearly every CV
pipeline; niche value only for region-occupancy probes on huge masks.

---

## The dividing line

Everything above the **#6/#7 area** shares the RDF profile: *big, sparse,
clustered, directed, queried by point/neighbour, in both directions, with
updates.* Everything toward the bottom drifts into **scan-heavy or
already-fits-in-RAM** territory, where the decode cost stops paying for itself.

**Rule of thumb for a new idea:** score it on the five dimensions above. If
*query fit* and *bottleneck relief* aren't both ≥4, the K2-tree is probably the
wrong tool — reach for a B+tree, Roaring bitmap, or a flat array instead.

> Scores are deliberately transparent judgment calls, not empirical constants.
> Adjust the weights or per-app scores for your context — the framework, not the
> exact decimals, is the deliverable.
