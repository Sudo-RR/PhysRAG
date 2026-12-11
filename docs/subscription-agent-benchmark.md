# Subscription-only agent retrieval benchmark

10 December 2026. **Thirty fresh Codex sessions completed or attempted; no paid API interface was used.** The three-arm smoke gate passed before the remaining tasks ran. This is a small mathematical-discovery experiment, independent of Frontier infrastructure. Its interrupted attempts make the complete A/B/C expenditure comparison inconclusive.

## Method

The [configuration](../experiments/graph-retrieval/subscription-agent-v1.json) fixes ten held-out tasks before inference: four concept discoveries (two undergraduate, two overview), three formal theorem retrievals (two Mathlib-1000, one Mathlib-100), and three physics tasks. Selection sorts SHA-256(`20261210:ID`) within those quotas, retaining only held-out tasks with indexed answers. The sampling proposal is experimental; it does not modify or freeze benchmark selection rules. The frozen evaluation configuration and all six query-file digests were checked.

Every arm has the same instructions, pinned source commits, answer criterion and limits: 20 attempted tool calls, 64,000 returned UTF-8 bytes in total, and a 240-second session deadline. A has regex grep and bounded Lean source reads; B adds ordinary PhysRAG lookup; C adds graph-ranked lookup instead. The lookup descriptions and result depth are identical in B/C. Source reads return at most 80 lines and grep at most 100 matches. Arm order rotates ABC/BCA/CAB by task. A discovery succeeds exactly when the returned declaration and declaring module match the frozen accepted answers. Explicit file-read compliance is reported separately, preserving the original success criterion.

Model **`gpt-6.2-sol`**, reasoning effort **`medium`**, reasoning summary **`none`**, CLI **`0.166.0`**. Every session confirmed the exact model/effort, OpenAI provider, no selected fast service tier, no inherited instruction-source files, an empty temporary working directory, and no environments. The adapter uses the installed CLI’s documented local stdio app-server interface, with its version-specific experimental dynamic-tool capability. It creates no production server or listener. No model fallback is permitted; sampling otherwise uses CLI defaults.

The host alone sees accepted answers, prior results and the local index. The agent receives only its task and bounded tool responses. Native execution, browsing, connectors, plugins, hooks and memory are disabled; unexpected tools fail closed. Absolute paths, traversal, non-Lean reads and excluded Tau Ceti files are refused. Some sessions still attempted to read a locally advertised Lean skill; the broker denied those reads and counted their costs. This is tool-capability isolation through a trusted local CLI, not an OS sandbox for the CLI process itself.

Frozen Mathlib: `e97ceade1435e4c0bcdcc604f771a524fa375b94`; Physlib: `22985cd1281c320ebf6a3dc30a2032c5b55ae83d`. Index digest: `sha256:779ff9e4ce93e7b69ac60d815927a16c05bc1404916b8398179eefb6df6195c8`; graph: `sha256:6135e584a43d510cf73f2f25396e493db943d4e7ffc03fad771be6651203ea7b`. Index files were rehashed and the graph loader verified its artifact. Existing caches lacked Git `HEAD` metadata; it was restored without fetching or changing objects. The index, graph and production retrieval defaults were unchanged.

## Primary ten-task results

| Arm | Accepted discoveries | Tool calls | Response bytes | Files explicitly read¹ | Task time² |
|---|---:|---:|---:|---:|---:|
| A | 10/10 | 68 | 178,325 | 12 | 140.5 s |
| B | 8/10 | 62 | 134,590 | 14 | 128.5 s |
| C | 9/10 | 56 | 147,627 | 14 | 118.3 s |

Tool calls count benchmark broker requests; CLI-internal bridge executions are not separately counted.
¹ Distinct successfully read Lean files per attempt, summed over tasks; grep hits are not explicit file reads. ² Host monotonic time from thread creation through completion/abort; excludes index loading, authentication and process startup.

| Arm | Input tokens | Output | Reasoning³ | Cached input³ | Total | Tokens / accepted discovery |
|---|---:|---:|---:|---:|---:|---:|
| A | 456,264 | 3,285 | 138 | 308,096 | 459,549 | 45,955 |
| B | ≥431,347 | ≥2,493 | ≥102 | ≥291,840 | ≥433,840 | Unavailable |
| C | 356,531 | 2,407 | 113 | 234,752 | 358,938 | 39,882 |

³ Cached input is included in input; reasoning is included in output. Do not add these subsets again. Cache-write input was reported as zero throughout. Counts are the CLI’s actual reported cumulative session totals, using the final snapshot once, not a sum of cumulative snapshots. No response bytes were converted to tokens. B’s ≥ values are observed lower bounds because one attempt was interrupted.

| Category | Tasks | A successes | B successes | C successes |
|---|---:|---:|---:|---:|
| concept | 4 | 4 | 3 | 3 |
| formal | 3 | 3 | 3 | 3 |
| physics | 3 | 3 | 2 | 3 |

Accepted successes with at least one successful explicit file read: A 9, B 8, C 9. Reading a file is not proof that the precise statement was checked or that a Lean proof was constructed.

## Failures and complete experiment expenditure

B’s integral-curve attempt requested 90 lines against the 80-line schema limit. An adapter validation exception aborted it; its last token snapshot is incomplete. Validation errors now return bounded tool errors, with a regression test. Existing attempts were retained, never rerun. B also returned a non-accepted operator declaration; C returned a non-accepted integral-curve declaration. One control physics attempt used the entire byte budget and returned an accepted answer without an explicit successful file read. Failures are included in the primary totals. The mid-run adapter repair is a comparability limitation, not evidence against ordinary retrieval.

Two earlier A setup failures are also retained: disabling the CLI Code Mode host disabled the tool bridge (27,705 reported tokens), and the next attempt failed on missing Git metadata before any token snapshot arrived. The first wrapper teardown also failed to remove its locked temporary directory; native-CLI launch and cleanup handling were corrected. These are setup costs, not successful discoveries.

| Arm | Attempts including setup | All-attempt observed total tokens | Complete? |
|---|---:|---:|---|
| A | 12 | ≥487,254 | No |
| B | 10 | ≥433,840 | No |
| C | 10 | 358,938 | Yes |

Across all 32 attempts, **at least 1,280,032 tokens** were reported. There is no reliable complete-experiment token total or A/B cost per success; unknown usage is not treated as zero. Primary A/C totals are complete, but their per-success figures above exclude the separately disclosed setup overhead. No aggregate expenditure excludes unsuccessful attempts silently.

## Subscription and interpretation limits

Every Codex attempt verified ChatGPT Plus authentication, ordinary subscription usage allowed, and zero funded/unlimited overflow credits. API-key and endpoint overrides were removed from the child environment; no key was used, no credits purchased, and no metered billing enabled. The adapter stops on missing subscription authentication, exhausted allowance, possible funded overflow, unavailable model or an isolation/accounting failure. This consumes existing allowance; subscription accounting is not a currency bill or a general API price comparison.

Claude Code was found in a standard native location outside PATH, but its read-only auth probe reported `authMethod: none`. Therefore the secondary inference adapter remains gated: no Claude tokens or authenticated model availability were tested. Official [authentication](https://code.claude.com/docs/en/authentication) and [CLI documentation](https://code.claude.com/docs/en/cli-reference) support a normal subscription login and headless output. **Do not use `--bare`**: [the headless guide](https://code.claude.com/docs/en/headless) says it bypasses subscription login and requires another provider authentication path. No OAuth token was extracted or repurposed.

The control solved all ten tasks. C used fewer reported primary-run tokens per accepted answer and
returned one fewer accepted answer. The run establishes that a subscription reasoning agent can use
these tools and expose actual usage through the [Codex stdio protocol](https://developers.openai.com/codex/app-server).
It does not establish a reliable three-way cost ranking or consistent savings: ten tasks, one attempt
each, the adapter repair, shared server caches, possible pretraining familiarity and incomplete
accounting limit that inference. Fresh sessions do not eliminate server cache reuse.
**No Frontier token saving is claimed.**

## Reproduction and evidence

Validation: 1,005 unique tests passed after repairs, one existing Windows symlink test skipped;
combined branch coverage was **99.23%**, above the unchanged 85% gate. The initial `physrag`
coverage target resolved to a pre-existing nested checkout on case-insensitive Windows, so the
coverage rerun used `src/physrag` explicitly in four disjoint file partitions. Two threat-model
formatting failures were fixed and its four tests rechecked. Adapter tests (15), type checks,
changed-file Ruff/format checks, doctor, source-registry validation and the raw-event audit passed.
[Validation logs](../experiments/graph-retrieval/results/subscription-agent-v1/validation/)
retain the failures and repairs; no coverage settings or thresholds were weakened.

From this Windows checkout with the locked dense environment and original local assets:

```powershell
.venv/Scripts/python.exe experiments/graph-retrieval/subscription_benchmark.py --phase smoke
.venv/Scripts/python.exe experiments/graph-retrieval/subscription_benchmark.py --phase remaining
.venv/Scripts/python.exe experiments/graph-retrieval/audit_subscription.py
```

Recorded attempts are not overwritten; `--resume` continues only unrun pairs after a diagnosed interruption. Re-execution requires a separately identified experiment, not deletion of evidence. The adapter is validated against CLI 0.166.0; experimental dynamic-tool fields and subscription model catalogs may change. The [raw JSONL, records, preflights, smoke gate and audit](../experiments/graph-retrieval/results/subscription-agent-v1/) are committed, with account email/IDs removed. No generated index, graph or credentials are committed. The experiment requires independent human benchmark/security review before any production decision.
