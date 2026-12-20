# Manual evaluation

Use a local simulator checkout. Record its commit and whether the working tree has changes, the embedding and Ollama models, and the index timestamp. For each question, record retrieved paths and line ranges, whether cited lines support the answer, and any missing or incorrect claims. Source paths and architecture can change between revisions; check the current files rather than assuming a result is correct.

| Question | Starting points to inspect | Expected behavior |
|---|---|---|
| What is the UI written in? | `docs/ux/README.md`, `package.json` | Identify React, TypeScript, and Material UI, supported by citations. |
| How does Instrumentation receive telemetry? | `README.md`, [simulator instrumentation guide](https://github.com/wmorgan69/light-controller-simulator/blob/main/docs/technical/building-instrumentation.md) | Identify MQTT and HTTP snapshot polling where supported by cited text. |
| How are local Compose services connected? | `README.md`, `deploy/docker/` | Describe the relationships actually present in retrieved configuration. |
| Where are building roles and access checks implemented? | `README.md`, `src/` | Provide supporting paths and avoid inventing authorization behavior. |
| How does the simulator control lighting on Mars? | None | Say the evidence is insufficient rather than inventing an integration. |

These are evaluation prompts, not automated assertions or a guarantee of correct answers. Do not record secrets or publish sensitive retrieved content.

## Deterministic search-mode evaluation

The fake-embedding regression fixture in `tests/python/core/test_indexing.py` runs the same
exact-identifier question through Semantic, Keyword, Hybrid and Iterative
retrieval. Its expected top source for every mode is `src/config.py`, containing
the `OLLAMA_MODEL` setting. This verifies reproducible retrieval on a controlled
fixture; it does not measure real-model answer quality.

The synthetic telemetry fixture in `tests/python/core/test_retrieval.py` replays three sets of
three fixed term lists, including database-related drift, and checks that
synthetic C# evidence reaches refinement and bootstrap documentation remains in
the final results among distractors. It does not guarantee that C# evidence
survives final ranking, that those sources are retrieved from a real index, or
that a model gives a supported answer.

Additional synthetic fixtures check that original-question term boosts reduce
generated-term drift even without a useful Hybrid bootstrap, while allowing
strong conceptual expansions without literal question words. These are
controlled examples, not evidence that the heuristic generalizes.

For the reported UI-language question, a synthetic fixture checks both initial
evidence and a gap filled by a literal search, then selects and cites the
fixture source using scripted model responses. These exercise three and four
total model calls respectively, not real-model quality. A reported
`mimo-v2.6:9b` run stopped after two searches with insufficient evidence;
the cause and whether this change helps remain unverified. Files outside the
scanner's supported extensions cannot supply indexed evidence; do not infer a
language or framework solely from an absent file.

For manual comparison, run the same cases against the same indexed revision and
record actual paths and line ranges for each mode:

| Question | Expected evidence or answer behavior |
|---|---|
| Where is `OLLAMA_MODEL` configured? | Cite the source that reads or defines this exact setting; do not treat incidental substring matches as the identifier. |
| How is the renderer initialized? | Retrieve the implementation and/or documentation that describes initialization, not an unrelated dependency lockfile. |
| Which version of `Three.js` is installed? | Include the manifest or lockfile entry when present; dependency questions must not be hidden by lockfile noise reduction. |
| How does the repository teleport to Mars? | State that indexed evidence is insufficient. Semantic search may return weakly related passages; do not turn those into a claimed feature. |

Compare all four modes on each question. Record source relevance separately
from answer citation support, errors, model calls and elapsed time. The
deterministic empty-result test covers Iterative; `answer_question`'s existing
no-source behavior is also tested without a model call. Real-model assessment of
insufficient evidence remains a manual check and must not be inferred from
these stubbed tests.

An earlier read-only proxy check with `llama3.1:8b` returned supporting cited
quotations twice for each question. It did not use the UI generation path or
the exact repository label. The subsequently deployed UI failed twice for
telemetry because the model attributed the quotation to the wrong source.
An initial evidence-selection AppTest with the real model selected supporting
telemetry evidence twice but selected irrelevant 3D evidence twice despite a
supporting option. Selection relevance remains an acceptance blocker. See the
[iterative search guide](technical/iterative-search.md) for the earlier
uncommitted workspace module hashes.

## Performance and deployment checks

1. Follow the [deployment guide](deployment.md) for either a local mount or a managed clone. Record which mode was used and the exact source revision.
2. Refresh the index once to store the fast-check metadata. Ask the same question twice; record the on-screen repository-check, retrieval, model-response and total seconds separately. The first request may include embedding and Ollama model loading.
3. Check that opening/reloading the page neither rebuilds nor fetches the repository. Add, edit, rename or delete a supported file in a local test checkout, or explicitly update the managed clone. The next question must require an index refresh before using changed content.
4. With a compatible NVIDIA Docker engine, compare CPU mode with the GPU override using the same model, source revision and question. Use `ollama ps` and `nvidia-smi` to record actual offload and VRAM use; configured GPU access alone does not prove acceleration.
5. If testing a smaller model, record the exact model tag and assess citation quality alongside latency. A faster response is not proof of a correct answer.

Metadata-only change checks are not a security integrity mechanism. If another tool preserves file identity, size and all checked timestamps, refresh explicitly. Network, filesystem, hardware and model-loading differences can dominate results; do not generalize one laptop's timings.
