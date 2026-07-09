#!/usr/bin/env bash
#
# Standalone build for the K2-tree vs B+tree scan benchmark.
#
# The full project build (`make all`) pulls in protobuf/abseil, which can clash
# with a very new system protobuf under the project's strict `-Werror -pedantic`
# flags. This benchmark only needs the K2-tree data structure, so we compile it
# directly against the handful of k2tree source files plus the already-built
# C k2-tree library. It does NOT need protobuf.
#
# Prerequisites (run once):
#   ./fetch_deps.sh                 # pull lib/c-k2tree-dyn
#   mkdir -p build && cd build && cmake .. && make k2dyn_custom_mem RDFCacheK2_Memory
#     (or just run `make all` once far enough to build those two static libs)
#
# Usage:
#   ./benchmarks/build_k2_vs_btree.sh
#   ./build/k2_vs_btree_scan_benchmark results.csv [sizes...]

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CXX="${CXX:-clang++}"

K2LIB="build/libk2dyn_custom_mem.a"
MEMLIB="build/libRDFCacheK2_Memory.a"

if [[ ! -f "$K2LIB" || ! -f "$MEMLIB" ]]; then
  echo "Missing prebuilt libs ($K2LIB / $MEMLIB)." >&2
  echo "Build them first, e.g.: (cd build && cmake .. && make k2dyn_custom_mem RDFCacheK2_Memory)" >&2
  exit 1
fi

INCS=(-Icore -Icore/k2tree -Iutils -Imemory -Ithird_party/tlx -Ilib/c-k2tree-dyn/include)

SRCS=(
  benchmarks/k2_vs_btree_scan_benchmark.cpp
  core/k2tree/K2TreeMixed.cpp
  core/k2tree/K2TreeBulkOp.cpp
  core/k2tree/FullScanner.cpp
  core/k2tree/BandScanner.cpp
  core/k2tree/EmptyScanner.cpp
  core/k2tree/NullScanner.cpp
  core/k2tree/K2QStateWrapper.cpp
  core/k2tree/block_serialization.cpp
  core/k2tree/block_stats.cpp
  utils/serialization_util.cpp
)

echo "Building build/k2_vs_btree_scan_benchmark ..."
"$CXX" -std=c++17 -O3 -DNDEBUG "${INCS[@]}" \
  "${SRCS[@]}" "$K2LIB" "$MEMLIB" \
  -o build/k2_vs_btree_scan_benchmark

echo "Done: build/k2_vs_btree_scan_benchmark"
