//
// K2-tree vs B+tree micro-benchmark for scanning RDF triples.
//
// Goal: reproduce, at a *small and fast* scale, the thesis observation that
// B-trees scan sequential data faster than K2-trees, without needing the
// impractically large datasets where the effect becomes obvious in absolute
// wall-clock time.
//
// Key idea: we report throughput as *nanoseconds per triple* instead of total
// wall-clock at one huge fixed N. The per-point cost of decoding a K2-tree
// point (bit-level tree traversal) versus streaming a B+tree leaf is
// size-independent, so it shows up clearly even at 10K..4M points. Sweeping N
// exposes the trend that extrapolates to the impractically large sizes.
//
// Four experiments, each comparing K2TreeMixed against tlx::btree_set:
//   A) Sequential read  - full scan of every (subject, object) pair.
//   B) Random read      - point membership lookups (has / find).
//   C) Sequential write - insert points in sorted order.
//   D) Random write     - insert points in shuffled order.
//
// Each experiment is run over two data distributions:
//   - uniform : sparse uniformly-random points  (K2-tree worst case)
//   - cluster : dense square blocks             (RDF-realistic, K2-tree best case)
//
// Output is CSV, matching the style of the other benchmarks in this directory.
//

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <string>
#include <unordered_set>
#include <utility>
#include <vector>

#include "k2tree/K2TreeBulkOp.hpp"
#include "k2tree/K2TreeMixed.hpp"

#include <tlx/container/btree_set.hpp>

using namespace k2cache;

using Point = std::pair<uint64_t, uint64_t>;
using BTree = tlx::btree_set<Point>;

// ---------------------------------------------------------------------------
// Timing helpers
// ---------------------------------------------------------------------------
using Clock = std::chrono::high_resolution_clock;

static double ns_since(const Clock::time_point &start) {
  auto end = Clock::now();
  return static_cast<double>(
      std::chrono::duration_cast<std::chrono::nanoseconds>(end - start)
          .count());
}

// Median of repeated measurements to reduce noise.
static double median(std::vector<double> v) {
  std::sort(v.begin(), v.end());
  size_t n = v.size();
  if (n == 0)
    return 0.0;
  return (n % 2) ? v[n / 2] : 0.5 * (v[n / 2 - 1] + v[n / 2]);
}

// ---------------------------------------------------------------------------
// Data generation. Both structures always receive the *same* point set.
// ---------------------------------------------------------------------------
static std::vector<Point> gen_uniform(uint64_t num_points, uint64_t universe,
                                      uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::uniform_int_distribution<uint64_t> dist(0, universe - 1);

  std::vector<Point> points;
  points.reserve(num_points);
  // Dedup with a hash set keyed on a packed 128-bit-ish key.
  std::unordered_set<uint64_t> seen;
  seen.reserve(num_points * 2);
  while (points.size() < num_points) {
    uint64_t s = dist(rng);
    uint64_t o = dist(rng);
    // Pack into 64 bits assuming universe fits in 32 bits (true for our sweeps).
    uint64_t key = (s << 32) ^ o;
    if (seen.insert(key).second)
      points.emplace_back(s, o);
  }
  return points;
}

static std::vector<Point> gen_cluster(uint64_t num_points, uint64_t universe,
                                       uint64_t radius, uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::uniform_int_distribution<uint64_t> dist(radius, universe - radius - 1);
  std::unordered_set<uint64_t> seen;
  seen.reserve(num_points * 2);
  std::vector<Point> points;
  points.reserve(num_points);
  while (points.size() < num_points) {
    uint64_t cs = dist(rng);
    uint64_t co = dist(rng);
    for (uint64_t s = cs - radius; s <= cs + radius && points.size() < num_points;
         s++) {
      for (uint64_t o = co - radius;
           o <= co + radius && points.size() < num_points; o++) {
        uint64_t key = (s << 32) ^ o;
        if (seen.insert(key).second)
          points.emplace_back(s, o);
      }
    }
  }
  return points;
}

// ---------------------------------------------------------------------------
// Result row
// ---------------------------------------------------------------------------
struct Row {
  std::string distribution;
  uint64_t num_points;
  // ns per point
  double k2_seq_read;
  double bt_seq_read;
  double k2_rand_read;
  double bt_rand_read;
  double k2_seq_write;
  double bt_seq_write;
  double k2_rand_write;
  double bt_rand_write;
  // memory
  uint64_t k2_bytes;
  uint64_t bt_bytes_est;
};

static K2TreeConfig make_config() {
  K2TreeConfig cfg{};
  cfg.treedepth = 32;
  cfg.max_node_count = 256;
  cfg.cut_depth = 0;
  return cfg;
}

// Build a K2-tree from a point set.
static K2TreeMixed build_k2(const std::vector<Point> &pts) {
  K2TreeMixed tree(make_config());
  K2TreeBulkOp op(tree);
  for (const auto &p : pts)
    op.insert(p.first, p.second);
  return tree;
}

static uint64_t bt_bytes_estimate(const BTree &bt) {
  const auto &s = bt.get_stats();
  const uint64_t leaf_bytes =
      static_cast<uint64_t>(s.leaves) * s.leaf_slots * sizeof(Point);
  const uint64_t inner_bytes = static_cast<uint64_t>(s.inner_nodes) *
                               s.inner_slots *
                               (sizeof(Point) + sizeof(void *));
  return leaf_bytes + inner_bytes;
}

// ---------------------------------------------------------------------------
// Experiments
// ---------------------------------------------------------------------------
static const int kReps = 5;

static void run_case(const std::string &dist_name,
                     const std::vector<Point> &pts, Row &row) {
  const uint64_t n = pts.size();
  row.distribution = dist_name;
  row.num_points = n;

  // Prepare a sorted copy (for sequential writes) and a shuffled copy.
  std::vector<Point> sorted_pts = pts;
  std::sort(sorted_pts.begin(), sorted_pts.end());
  std::vector<Point> shuffled_pts = pts;
  std::mt19937_64 shuf_rng(0xC0FFEE);
  std::shuffle(shuffled_pts.begin(), shuffled_pts.end(), shuf_rng);

  // Lookup workload: half existing (random subset), half likely-missing.
  std::vector<Point> lookups;
  {
    std::mt19937_64 rng(0xBEEF);
    std::uniform_int_distribution<uint64_t> pick(0, n - 1);
    std::uniform_int_distribution<uint64_t> miss(0, (1ULL << 31));
    size_t m = std::min<uint64_t>(n, 200000);
    lookups.reserve(m);
    for (size_t i = 0; i < m; i++) {
      if (i & 1)
        lookups.push_back(pts[pick(rng)]);
      else
        lookups.emplace_back(miss(rng), miss(rng));
    }
  }

  // Persistent structures used by the read experiments.
  K2TreeMixed k2 = build_k2(pts);
  BTree bt;
  bt.bulk_load(sorted_pts.begin(), sorted_pts.end());

  row.k2_bytes = k2.measure_in_memory_size().total_bytes;
  row.bt_bytes_est = bt_bytes_estimate(bt);

  volatile uint64_t sink = 0; // stop the compiler eliding scans/lookups

  // --- A) Sequential read (full scan) -------------------------------------
  {
    std::vector<double> k2v, btv;
    for (int r = 0; r < kReps; r++) {
      uint64_t chk = 0;
      auto scanner = k2.create_full_scanner();
      auto t = Clock::now();
      while (scanner->has_next()) {
        auto p = scanner->next();
        chk += p.first ^ p.second;
      }
      k2v.push_back(ns_since(t) / n);
      sink += chk;

      chk = 0;
      t = Clock::now();
      for (const auto &p : bt)
        chk += p.first ^ p.second;
      btv.push_back(ns_since(t) / n);
      sink += chk;
    }
    row.k2_seq_read = median(k2v);
    row.bt_seq_read = median(btv);
  }

  // --- B) Random read (point lookup) --------------------------------------
  {
    std::vector<double> k2v, btv;
    for (int r = 0; r < kReps; r++) {
      uint64_t chk = 0;
      auto t = Clock::now();
      for (const auto &q : lookups)
        chk += k2.has(q.first, q.second) ? 1u : 0u;
      k2v.push_back(ns_since(t) / lookups.size());
      sink += chk;

      chk = 0;
      t = Clock::now();
      for (const auto &q : lookups)
        chk += (bt.find(q) != bt.end()) ? 1u : 0u;
      btv.push_back(ns_since(t) / lookups.size());
      sink += chk;
    }
    row.k2_rand_read = median(k2v);
    row.bt_rand_read = median(btv);
  }

  // --- C) Sequential write (insert sorted) --------------------------------
  {
    std::vector<double> k2v, btv;
    for (int r = 0; r < kReps; r++) {
      {
        K2TreeMixed t2(make_config());
        K2TreeBulkOp op(t2);
        auto t = Clock::now();
        for (const auto &p : sorted_pts)
          op.insert(p.first, p.second);
        k2v.push_back(ns_since(t) / n);
        sink += t2.size();
      }
      {
        BTree b2;
        auto t = Clock::now();
        for (const auto &p : sorted_pts)
          b2.insert(p);
        btv.push_back(ns_since(t) / n);
        sink += b2.size();
      }
    }
    row.k2_seq_write = median(k2v);
    row.bt_seq_write = median(btv);
  }

  // --- D) Random write (insert shuffled) ----------------------------------
  {
    std::vector<double> k2v, btv;
    for (int r = 0; r < kReps; r++) {
      {
        K2TreeMixed t2(make_config());
        K2TreeBulkOp op(t2);
        auto t = Clock::now();
        for (const auto &p : shuffled_pts)
          op.insert(p.first, p.second);
        k2v.push_back(ns_since(t) / n);
        sink += t2.size();
      }
      {
        BTree b2;
        auto t = Clock::now();
        for (const auto &p : shuffled_pts)
          b2.insert(p);
        btv.push_back(ns_since(t) / n);
        sink += b2.size();
      }
    }
    row.k2_rand_write = median(k2v);
    row.bt_rand_write = median(btv);
  }

  (void)sink;
}

int main(int argc, char **argv) {
  // Defaults keep total runtime to a few seconds; override on the CLI.
  std::string out_file = (argc > 1) ? argv[1] : "k2_vs_btree_results.csv";

  // Size sweep. Small enough to run fast, wide enough to reveal the trend.
  std::vector<uint64_t> sizes = {10000, 100000, 1000000, 4000000};
  if (argc > 2) {
    sizes.clear();
    for (int i = 2; i < argc; i++)
      sizes.push_back(std::stoull(argv[i]));
  }

  // Universe kept modest so uniform data is sparse but IDs fit in 32 bits.
  const uint64_t universe = 1ULL << 24; // ~16.7M per axis
  const uint64_t cluster_radius = 8;     // 17x17 dense blocks

  std::ofstream ofs(out_file);
  ofs << "distribution,num_points,"
         "k2_seq_read_ns,bt_seq_read_ns,"
         "k2_rand_read_ns,bt_rand_read_ns,"
         "k2_seq_write_ns,bt_seq_write_ns,"
         "k2_rand_write_ns,bt_rand_write_ns,"
         "k2_bytes,bt_bytes_est\n";

  for (uint64_t n : sizes) {
    std::cerr << "Running n=" << n << " ..." << std::endl;

    std::vector<std::pair<std::string, std::vector<Point>>> datasets = {
        {"uniform", gen_uniform(n, universe, 42)},
        {"cluster", gen_cluster(n, universe, cluster_radius, 42)},
    };

    for (auto &d : datasets) {
      Row row;
      run_case(d.first, d.second, row);
      ofs << row.distribution << "," << row.num_points << "," << row.k2_seq_read
          << "," << row.bt_seq_read << "," << row.k2_rand_read << ","
          << row.bt_rand_read << "," << row.k2_seq_write << ","
          << row.bt_seq_write << "," << row.k2_rand_write << ","
          << row.bt_rand_write << "," << row.k2_bytes << "," << row.bt_bytes_est
          << "\n";
      ofs.flush();

      std::cerr << "  " << row.distribution << " n=" << row.num_points
                << " | seq_read k2/bt=" << row.k2_seq_read << "/"
                << row.bt_seq_read << " ns | bytes k2/bt=" << row.k2_bytes << "/"
                << row.bt_bytes_est << std::endl;
    }
  }

  std::cerr << "Wrote " << out_file << std::endl;
  return 0;
}
