# Copilot instructions for RDFCacheK2

RDFCacheK2 is a C++17 caching layer for RDF triple stores built on dynamic, compressed
K2-trees (one K2-tree per predicate). It evaluates SPARQL Basic Graph Patterns and exposes
a TCP server with a length-prefixed protobuf protocol. See `README.md` for the full picture.

## Build, test, and lint

Building is orchestrated by the top-level `Makefile`, not raw CMake. The three-stage
`make all` target must run in order because CMake depends on generated protobuf code and
fetched submodules:

- `make all` — full Release build: `proto-build` (generate C++/Java protobuf) → `build-libs`
  (`./fetch_deps.sh` + build the ntparser) → `build` (cmake configure + compile into `build/`).
- `make all-debug` — Debug build (`-DCMAKE_BUILD_TYPE=Debug`).
- `make re` / `make re-debug` — clean rebuild.
- `CACHE_CORES_BUILD=8 make all` — control build parallelism (defaults to `nproc`).

A first checkout requires `./fetch_deps.sh` to pull three external repos: `c-k2tree-dyn`
(git submodule), `ntparser`, and `external-sort`. The `lib/` directory is gitignored and
populated by this script.

Tests use Google Test and are only built when CMake finds GTest (`find_package(GTest QUIET)`).
Each test is a standalone executable registered with CTest.

- Run the whole suite: `cd build && ctest -j$(nproc) .`
- Run one test binary directly: `./build/k2tree_tests` (or `./build/bgp_processor_test`, etc.).
- Run one CTest case by name: `cd build && ctest -R cache_replacement_test`.
- `CTestCustom.cmake` deliberately ignores `test_external_sort` and `test_inplace_quicksort`
  in CTest runs.

Formatting: `make format` (or `./format.sh`) runs `clang-format -style=file` over all
`*.cpp`/`*.hpp` except `lib/`. The style in `clang-format.txt` is Linux-kernel-based
(4-space access offset). The build compiles with `-Wall -Wextra -pedantic -Werror`, so
warnings break the build. `./gcc-clang-checker.sh` verifies the project builds and tests
under both GCC and Clang.

## Architecture

Request flow (server): `CacheServer` (TCP listener + worker pool, `network/server/`) →
`CacheServerTaskProcessor` routes each request to one of three paths — triple-pattern
streaming (`network/streaming/`), BGP query evaluation (`query_engine/`), or update sessions
(`network/server/session/UpdaterSession`). All three go through `CacheContainer`
(`cache/`), the runtime facade wiring together the predicate manager, replacement policy,
FIC, and node-ID mapping.

Storage model: RDF triples are stored as one dynamic K2-tree per predicate, each encoding
`(subject, object)` pairs of numeric IDs. `core/k2tree/K2TreeMixed` is the central data
structure (insert/remove/has/scan/serialize), wrapping the C library in `lib/c-k2tree-dyn`.
`core/nodeids/` maps RDF terms ↔ numeric IDs; the K2-trees only ever deal in numeric IDs.

Caching: `core/manager/` loads/unloads per-predicate K2-trees on demand from the on-disk
index file. `core/replacement/` implements eviction (`lru` / `frequency` / `none`) against a
memory budget. `core/fic/` (Fully Indexed Cache) is an optional second-level cache that
materializes small predicates into direct subject→objects / object→subjects maps.

Query engine: `query_engine/query_processing/BGPProcessor` resolves term IDs and builds an
iterator chain; `BGPOpsFactory` picks a join operator (`bgpops/`, e.g. cross-product,
intersection, hash join) based on how variables are shared across triple patterns.

The offline indexing pipeline (`core/builder/`, driven by `scripts/` tools and
`build_index_all.py`) is separate from the server: N-Triples → binary triples → external
sort by predicate → K2-tree index file. `template_config.ini` holds indexing parameters.

## Conventions

- All C++ code lives in the `k2cache` namespace.
- Include-path is flat: every module dir (`core`, `network`, `cache`, `memory`, `utils`,
  `query_engine`, `algorithms`, generated proto) is on the include path, so headers are
  included by basename (`#include "K2TreeMixed.hpp"`), not by relative path.
- Header guards follow `RDFCACHEK2_<NAME>_HPP` (no `#pragma once`).
- Calls into the C K2-tree library are wrapped in `extern "C" { ... }` blocks.
- Binary serialization goes through the endian-safe helpers in `utils/serialization_util`
  (e.g. `write_u32`/`read_u32`); classes expose `write_to_ostream` / `read_from_istream`.
  Do not write raw structs directly to streams.
- I/O is abstracted behind the `I_IOStream` / `I_IStream` / `I_OStream` / `I_FileRWHandler`
  interfaces in `utils/`; tests use the string-backed mocks in `test/mock_structures/`.
- Executables are split by directory: `scripts/` = CLI tools, `benchmarks/` = perf harnesses,
  `experiments/` = correctness validation, `test/` = GTest. Each `.cpp` there is its own
  binary registered in `CMakeLists.txt`.
- Adding a test means: add the `.cpp` under `test/`, then add matching `add_executable` /
  `target_link_libraries` (link `${DEFAULT_LIBS}` + GTest + `pthread`, plus `MockStructureLib`
  if using mocks) and an `add_test` entry inside the `if (GTest_FOUND)` block of `CMakeLists.txt`.
- `proto/*.proto` are the source of truth for the wire protocol; regenerate with
  `make proto-build` after editing (output in `proto/generated/`, which is gitignored).
