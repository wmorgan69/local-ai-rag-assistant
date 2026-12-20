# Incremental index refresh specification

**Status:** Implemented; benchmark pending.

**First recorded in Git:** 2026-12-13

**Implementation first recorded:** 2026-12-13

## Goal

The implemented refresh optimization reuses chunks for unchanged files, while
retaining chunk-vector reuse and safe publication of a complete replacement
index. Benchmarking its benefit remains pending: hashing still requires reading
file contents, and scanning or writing the complete index may dominate the
remaining time.

Today [indexing.py](../../packages/python/src/rag_repo/core/indexing.py) reuses vectors for
matching chunk text in a compatible index, but refresh still scans and chunks
the repository and constructs and writes a new FAISS index.
[scanner.py](../../packages/python/src/rag_repo/core/scanner.py) reads and hashes source contents
on builds, applies exclusions and secret detection, and checks for observed
changes during scanning. Question-time freshness checks normally use
filesystem metadata and can miss metadata-preserving edits. Refresh remains
the way to check contents explicitly.

## User experience

- Keep the existing initial build and explicit **Build / refresh index**
  behavior. Do not fetch repositories or refresh automatically.
- Report refresh progress and a concise, clearly labeled completion summary:
  current indexed files with unchanged content, new or modified files, and
  previously indexed files removed or no longer eligible. Counts are per file,
  not per chunk. A rename counts as a removal and an addition.
- Continue to display skipped-file warnings and build errors. Do not expose
  content, hashes, or secret values in progress or summary messages.
- A first build or a refresh without a usable manifest reports a normal full
  scan and chunking pass, not a misleading reuse count. Preserve existing
  stale-index and **All repositories** readiness rules.

## Implemented refresh behavior

1. Select the current candidate paths using the existing Git listing, ignore
   rules and exclusions. Apply the existing file, path, symlink, size, encoding,
   binary and secret checks on every refresh. Read eligible candidate content
   and hash its bytes; do not use timestamps alone as proof of unchanged content.
   Preserve repository-wide secret redaction of skipped-file details, including
   when a secret occurs in a different file.
2. Store a versioned per-file manifest with the published index generation.
   For each indexed file, record its repository-relative path, content hash and
   ordered chunk association. Store no secret values or additional copies of
   source text; chunks remain in the existing index metadata. Validate manifest
   structure, bounds, paths and chunk associations before reuse.
3. If an eligible file has the same path and hash as a manifest entry, reuse its
   ordered chunks and source line ranges. Otherwise split its current text and
   use its current path and lines. A rename is treated as removed plus added;
   existing text-based vector reuse may still avoid embedding identical chunks.
4. Build the new chunk sequence deterministically from the current eligible
   files. Never carry forward chunks for deleted, ignored, excluded, unreadable,
   oversized, binary, secret-containing or otherwise skipped files. Continue
   applying repository and index resource limits to the full new snapshot,
   including reused data.
5. Reuse compatible vectors by chunk text as today; embed only chunks without a
   reusable vector. `EMBEDDING_REUSE=0` continues to force full re-embedding,
   even when file chunks can be reused. Model contents changing under the same
   identifier still require that setting.
6. Construct the complete new FAISS index and metadata, including the manifest,
   in a new generation. Verify the repository state and publish the pointer
   only after all files are written successfully. A failed or interrupted build
   leaves the previously published generation usable. Retain the existing
   locking and generation storage limits; do not mutate a live index in place.

The manifest is an optimization, not authority to bypass the current scan
policy. In particular, cached chunks must not bypass checks whose results or
redaction depend on other files. The index volume remains trusted local state;
this feature does not authenticate persisted indexes.

### Refresh flow

The chart summarizes the implemented process. Every candidate still passes
the current scan policy before any cached chunks are reused.

```mermaid
flowchart TD
    Start["Initial build or explicit refresh"] --> Lock["Acquire existing build lock"]
    Lock --> Manifest{"Usable, compatible per-file manifest?"}
    Manifest -->|Yes| Enable["Enable file-chunk reuse"]
    Manifest -->|No| Full["Use full scan and chunking; report why reuse is unavailable"]
    Enable --> Candidates["List current candidates using Git, ignore rules and exclusions"]
    Full --> Candidates
    Candidates --> More{"More candidates?"}
    More -->|Yes| Checks["Read each candidate and apply current safety checks"]
    Checks --> Eligible{"File eligible for indexing?"}
    Eligible -->|No| Skip["Exclude its prior chunks; retain skipped-file details"]
    Eligible -->|Yes| Hash["Hash current file bytes"]
    Hash --> Match{"Same path and hash in usable manifest?"}
    Match -->|Yes| Reuse["Reuse ordered chunks and source line ranges"]
    Match -->|No| Split["Chunk current text with current path and source lines"]
    Skip --> More
    Reuse --> More
    Split --> More
    More -->|No| Snapshot["Assemble deterministic current chunk sequence; enforce full-snapshot limits"]
    Snapshot --> Redact["Finalize warnings with repository-wide secret redaction"]
    Redact --> VectorMode{"Vector reuse enabled and prior vectors compatible?"}
    VectorMode -->|Yes| Vectors["Reuse vectors by chunk text; embed unmatched chunks"]
    VectorMode -->|No| Embed["Embed all current chunks"]
    Vectors --> Stage["Write complete FAISS index, metadata and manifest to a new generation"]
    Embed --> Stage
    Stage --> Verify{"Writes complete, storage limits met and repository-state checks pass?"}
    Verify -->|No| Abort["Abort publication; preserve any prior published generation"]
    Verify -->|Yes| Publish["Publish new generation pointer"]
    Publish --> Summary["Report completion and per-file counts without sensitive values"]
```

Deleted paths never enter the current snapshot. Renames count as a removal and
an addition, although identical chunk text may still reuse vectors.
`EMBEDDING_REUSE=0` takes the full-embedding path without disabling file-chunk
reuse. Any build error or interruption aborts publication, not just a failed
final verification. Repository-state checks retain the race limitations
described below.

## Compatibility and failure handling

- Reuse chunks only for the same repository and compatible manifest format,
  scan policy and chunking settings. Continue existing vector compatibility
  checks for the embedding model and dimensions; never mix incompatible
  vectors.
- An older index without a manifest remains readable under existing rules.
  Its next refresh performs a full scan and chunking pass, can still reuse
  compatible vectors, and publishes a manifest for later refreshes.
- A missing, invalid or incompatible manifest prevents chunk reuse, not the
  safety checks. Report the reason through the existing warning/logging
  mechanisms and perform a full scan and chunking pass; do not silently claim
  incremental reuse. Preserve existing behavior for an incompatible or
  unreadable prior vector index.
- Maintain the current content fingerprint and freshness behavior. The
  before/after filesystem-state checks detect observed concurrent changes but
  are not a guarantee against metadata-preserving races; document that
  limitation rather than claiming a transactional filesystem snapshot.
- Do not add a separate shared cache, background watcher, direct FAISS
  mutation, new dependency or configuration switch as part of this proposal.

## Verification and acceptance

- Compare incremental refresh against a clean full build for the same snapshot:
  indexed paths, chunk text and order, line citations, skipped-file reporting,
  content fingerprint and retrieval results must agree, using deterministic
  fake embeddings.
- Test no changes, one edited file, added and deleted files, rename, ignore-rule
  changes, changed chunk boundaries and line numbers, and a file becoming
  binary, oversized, unreadable, a symlink or secret-containing. Verify that
  removed and newly ineligible content cannot be retrieved.
- Test cross-file secret redaction and changes to scan policy, chunk settings,
  embedding model and `EMBEDDING_REUSE`. Verify older indexes, malformed or
  mismatched manifests, and vector reuse failures have the specified behavior.
- Test observed changes during scanning and before publication, failed writes,
  storage limits and interruption. The old published index must remain
  loadable; never publish partial metadata, manifest or vectors.
- Verify progress and counts, including first build, no changes, skipped files
  and rename, without revealing sensitive values. Check the summary on desktop
  and mobile layouts.
- Benchmark the existing full-refresh baseline and incremental refresh on
  representative repositories
  with no changes and with a small document edit, using the same environment
  and embedding model. Record file and chunk counts, bytes, scan, chunking,
  embedding and index-writing times, total time and memory or storage impact.
  Compare repeated runs and report the method and limitations; do not promise a
  speedup. If chunk reuse yields no meaningful benefit, document the result and
  evaluate whether further optimization is warranted.
