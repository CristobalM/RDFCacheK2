# Beyond RDF: where else the K2-tree fits (and the mobile/battery question)

RDF is just one instance of what the K2-tree really is: a **compressed,
dynamic representation of a sparse binary matrix** (equivalently, a sparse
directed graph) that answers *point*, *neighbour/band*, and *2D-range* queries
without decompressing the whole thing. Anywhere that shape shows up, the same
trade-off from our benchmarks applies:

> **Trades CPU (bit-level traversal, ~40–600 ns/point) for space (~48× smaller on
> clustered data). Wins wherever memory / I/O / bandwidth is the bottleneck and the
> access pattern is point/neighbour/range — loses on full scans and
> incompressible data.**

So the reusable rule for spotting a good fit is three questions:

1. **Is the data a sparse binary relation?** (A ↔ B pairs: edges, occurrences,
   memberships, occupancy.)
2. **Is it clustered / compressible?** (Not uniform-random.)
3. **Is it queried by point / neighbour / region — not full scan?**

Three yeses → the K2-tree is a candidate. Let's map that onto real domains.

---

## 1. Domains that fit (non-RDF)

| Domain | The sparse binary matrix | Typical query | Fit |
|---|---|---|---|
| **Web / social graphs** | page × page links, user × user follows | followers/following, "is there an edge?" | **Strong** — the original K2-tree use case; huge, clustered, neighbour queries |
| **Recommender systems** | user × item interactions | "did user touch item?", a user's items, an item's users | **Strong** — sparse, popularity-clustered, bidirectional lookups |
| **Geospatial / raster** | occupancy over a 2D grid (POIs, land cover, masks) | "anything in this region?", range queries | **Strong** — K2-tree *is* a compressed quadtree; range-native |
| **Network security / telemetry** | host × host flows, IP talk-to matrix | "did A talk to B?", A's peers | **Strong** — massive, sparse, point/neighbour |
| **Bioinformatics** | protein × protein interactions, Hi-C genomic contacts, k-mer presence | contacts of a locus, membership | **Strong** — sparse 2D, region/point |
| **Bitmap / inverted indexes** | term × document | boolean/adjacency queries | **Moderate** — competes with Roaring bitmaps; K2 wins on 2D locality + bidirectionality, loses on pure AND-scans |
| **Binary images / masks** | foreground pixels | region occupancy, connected-region probes | **Moderate** — great compression, but many CV ops scan all pixels |
| **Spatial games / simulation** | occupancy / collision grid | "is this cell/region occupied?" | **Moderate** — compact & range-friendly, but hot inner loops may prefer flat grids |
| **Scientific sparse matrices** | nonzero pattern | SpMV, factorization | **Poor** — those iterate *all* nonzeros (a scan); per-nonzero decode overhead hurts |
| **Any dense / uniform-random relation** | — | — | **Poor** — barely compresses; decode cost is pure waste |

The pattern in the "Strong" rows is identical to RDF: **big, sparse, clustered
adjacency, queried by point and neighbour, in both directions, with updates** —
which is exactly what the K2-tree was built for.

---

## 2. The mobile question — does it add CPU cost and drain battery?

Your intuition is half right, and the half that's wrong is the interesting part.

**Yes**, decoding a K2-tree point is more ALU work than reading a B+tree leaf. If
the alternative structure *also* fits in the phone's RAM, the K2-tree burns more
CPU and therefore more battery for the same query. In that regime your worry is
correct — don't pay compute you don't need.

**But battery is spent on energy-per-*useful-query*, not energy-per-decode**, and
on mobile the dominant energy costs are **not** the CPU:

### The mobile energy hierarchy (approximate, order-of-magnitude)

| Operation | Energy (rough) | Relative |
|---|---|---|
| One 64-bit ALU / cache-resident op | ~1–100 **pJ** | 1× |
| One DRAM access | ~1–20 **nJ** | ~100–1000× |
| One random **flash** (UFS) read | ~1–10 **µJ** | ~10⁴–10⁶× |
| Transmit one **byte** over cellular (with tail) | ~0.1–1 **µJ/byte** | ~10⁴–10⁶× |

A K2-tree point decode is a few hundred cache-resident ops — **nanojoules**. A
single flash read or a few bytes over the radio is **microjoules**: three to six
orders of magnitude more. So on a phone the K2-tree *saves* energy whenever its
compactness:

- **Keeps the working set in RAM/cache instead of flash.** A 48× smaller
  structure is 48× more likely to stay resident. Replacing one ~5 µJ flash read
  with a ~0.7 µJ in-RAM decode is a **battery win**, not a loss — even though it's
  "more CPU."
- **Removes bytes from the radio.** For any app that *syncs* a graph (social,
  messaging, maps, recommendations), radio energy dominates everything. Sending
  48× fewer bytes ≈ 48× less transmit energy. This is the single biggest mobile
  lever, and it's pure upside.
- **Avoids a server round-trip entirely.** If the compact graph fits on-device,
  a query answered locally (nanojoules + no radio) replaces a network request
  (microjoules of radio + latency). Compactness is what makes "fits on-device"
  true.

### Concrete mobile use cases where it pays

- **Offline maps / routing**: store a compact regional occupancy / adjacency on
  the phone; answer "what's near here?" and routing-neighbour queries with no
  network. Compactness = more map per GB of flash *and* fewer flash reads.
- **On-device personal knowledge / assistant graph**: privacy-preserving local
  graph (contacts, files, app entities). RAM is scarce on phones; 48× density is
  the difference between resident and not.
- **Messaging / social**: cache the social/contact graph compactly; neighbour
  queries ("mutual friends") locally; sync deltas as tiny compressed payloads.
- **On-device recommendations**: keep the user×item interaction slice resident
  for instant, offline, private suggestions.

### Where it still drains battery for no reason (avoid)

- **Scan-heavy local workloads** (analytics over the whole matrix, SpMV, CV over
  all pixels): the decode cost is paid on every element and buys nothing — a flat
  layout is both faster and lower-energy.
- **Small data that already fits in RAM uncompressed**: compression saves no tier
  transition, so you'd pay CPU for nothing. Use a flat map (this is exactly the
  FIC tier's job in RDFCacheK2).
- **Incompressible / uniform data**: ~1.6× smaller doesn't change the storage
  tier or the radio bill, so the extra CPU is a net loss.

**Net mobile verdict:** the K2-tree is a good mobile fit precisely when
compactness changes the *tier* the data lives in (RAM vs flash) or removes bytes
from the *radio* — because those energies dwarf the decode cost. It is a bad fit
for scan-heavy local compute, where the added CPU is pure battery drain with no
offsetting I/O or radio saving.

You can quantify this for your own device with
[`mobile_energy_model.py`](mobile_energy_model.py), which combines our measured
decode times with device energy constants you can override:

```bash
python3 benchmarks/mobile_energy_model.py --row 4M --dist cluster
python3 benchmarks/mobile_energy_model.py --cpu-w 1.2 --flash-read-uj 4 --radio-nj-per-byte 300
```

---

## 3. A one-page decision framework (any domain, mobile or server)

Use the K2-tree when **all** hold:

1. Data is a **sparse binary relation** (pairs / occupancy / membership).
2. It is **clustered/compressible** (real-world graphs and geodata usually are).
3. Queries are **point / neighbour / region**, not full scans.
4. The bottleneck is **space, I/O, radio, or "does it fit at all"** — not raw CPU
   throughput on an already-resident dataset.

Reach for something else when:

- The workload is **scan/iterate-everything** → flat/columnar or a B+tree.
- The data is **incompressible** → compression buys nothing.
- Everything **already fits in RAM uncompressed and CPU is the bottleneck** → a
  plain map/B+tree is faster and (on mobile) lower-energy.

This is the same logic RDFCacheK2 already embodies: K2-trees for the compact,
randomly-queried, compressible bulk; flat/FIC layouts for the small, hot,
scan-heavy pieces. The domains change; the trade-off doesn't.
