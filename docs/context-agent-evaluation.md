# Subscription context-agent evaluation — 11 December 2026

The completed 17-task paired comparison does not establish agent token savings. Complete evidence packets reduce explicit source-file inspections, but the point estimate for total tokens per accepted discovery is almost unchanged from grep/read. Cross-encoding adds substantial local latency. These findings do not measure Frontier expenditure or recommend changing production defaults.

## Protocol and accounting

[Sealed protocol](../experiments/final-retrieval/PROTOCOL.md) and [configuration](../experiments/final-retrieval/agent-config.json) precede inference. The sample is disjoint from the previous 10-task pilot, drawn by a fixed hash rule from frozen retrieval-held-out queries: seven concept, five formal theorem, five physics tasks in the completed cohort. These are previously inspected continuity queries, not independent validation. Success means the exact accepted declaration and declaring module; no proof construction or Lean build is measured.

| Arm | Available tools |
| --- | --- |
| A | bounded grep and source read |
| B | A plus ordinary lookup |
| C | B plus context and lookup_context, checked graph prerequisites |
| D | C with the pinned cross-encoder |

All arms use V2 index `sha256:d0ccf27ed617959dc0c7e5246e98e2d9382a522dda5c84365778b0ced00582de`, identical source commits, instructions, 24 requests, 96,000 returned UTF-8 bytes, 300 seconds and rotated execution order. C/D use a shared 8,000-byte default packet budget. Graph prerequisites do not change candidate ranking. Reranking uses FP32 `gte-reranker-modernbert-base`, pinned revision `f7481e6055501a30fb19d090657df9ec1f79ab2c`; no production configuration changed. The frozen task/configuration pins exact graph, index-manifest, source and fixture hashes.

The locally installed Codex CLI 0.166.0 ran `gpt-6.2-sol`, reasoning effort `medium`, summary `none`, provider `openai`, with model fallback disabled. Every session confirmed those resolved values. The supported CLI app-server interface uses its versioned experimental dynamic-tool capability; this adapter is version-sensitive. Each run uses a new ephemeral session and empty temporary working directory. No inherited instruction sources, workspace environments, network sandbox access, shell, web, browser, unrelated MCP servers, plugins or alternative retrieval systems are exposed. Only the declared dynamic tools can return pinned source/evidence data. This is an audited harness boundary, not a claim that a general installed CLI is an adversarial security sandbox.

Every model turn passed subscription authentication and allowance checks: ChatGPT plan, ordinary usage permitted, no funded/unlimited overflow credits. No API keys, metered inference endpoints or paid API calls were used. The reserve gate stopped expansion at 70% primary and 22% secondary allowance used, preserving the predeclared 30% reserve. The run therefore contains 17 complete blocks and two additional B/C attempts for task 18, rather than the intended 30. No more subscription inference was attempted after that stop.

Machine-readable `thread/tokenUsage/updated` exposes cumulative input, cached-input, output, reasoning-output and total tokens. All 70 main attempts have final completed-turn telemetry. Cached tokens are a subset of input; reasoning tokens a subset of output. Total equals input plus output. The uncached-input-plus-output measure is secondary and is not a bill, compute estimate or subscription charge. No response-byte-to-token conversion is used. Cache-write input tokens are exposed as zero in every main attempt. Additional tool schemas contribute to the measured input overhead; A is not padded with unavailable tool definitions. Immutable retrieval backends and loaded model/index caches are shared within each collection phase, while agent sessions and histories are fresh.

## Matched results (17 tasks per arm)

Failed attempts remain in every expenditure numerator. File inspections below count distinct successfully read files within each task, summed over tasks; they exclude grep hits and evidence packets.

| Arm | Accepted | Total tokens | Tokens / accepted | Uncached input + output / accepted | Tool calls | Response bytes | File inspections | Wall seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 13/17 | 700,121 | 53,855 | 20,447 | 71 | 201,668 | 21 | 212.9 |
| B | 11/17 | 829,766 | 75,433 | 27,305 | 85 | 278,967 | 26 | 233.7 |
| C | 12/17 | 640,380 | 53,365 | 21,472 | 66 | 260,347 | 11 | 186.2 |
| D | 13/17 | 725,813 | 55,832 | 20,494 | 75 | 299,358 | 12 | 464.0 |


| Arm | Input | Cached input (subset) | Output | Reasoning output (subset) |
| --- | ---: | ---: | ---: | ---: |
| A | 696,270 | 434,304 | 3,851 | 465 |
| B | 825,426 | 529,408 | 4,340 | 661 |
| C | 637,109 | 382,720 | 3,271 | 348 |
| D | 722,371 | 459,392 | 3,442 | 172 |


Task-paired bootstrap: 2,000 draws, seed 20261211. Positive savings means fewer tokens per accepted discovery than A. These ratio intervals include successes and failures together; they are exploratory at this sample size.

| Arm vs A | Total-token saving, point | 95% interval | Uncached + output saving, point | 95% interval | Success-rate change 95% interval |
| --- | ---: | --- | ---: | --- | --- |
| B | -40.1% | -105.3% to 1.7% | -33.5% | -90.9% to 5.9% | -29.4% to 0.0% |
| C | 0.9% | -60.2% to 38.0% | -5.0% | -75.1% to 33.6% | -23.5% to 11.8% |
| D | -3.7% | -37.7% to 19.1% | -0.2% | -57.3% to 33.2% | -17.6% to 17.6% |

C uses 11 file inspections versus A’s 21, and 66 tool calls versus 71, while accepting one fewer task. D accepts the same number as A, costs slightly more reported tokens and takes 464 versus 213 seconds. The all-attempt D backend logs include 264 seconds in the cross-encoder. Local models use two CPU threads. Task time excludes preflight and backend setup; CPU jobs overlapped during expansion, so latency is descriptive rather than an isolated microbenchmark. Cache reuse is provider-controlled despite fresh agent sessions; prompt caching can affect cross-arm and execution-order comparisons.

The [initial 10-task snapshot](../experiments/final-retrieval/results/agent/initial-10-summary.json) had A/B/C/D successes 8/7/8/9 and tokens per accepted 55,120/79,993/43,025/49,129. Expansion weakened the apparent C/D advantage. The predeclared minimum of 30 tasks for a savings claim was not reached.

## Complete execution ledger and failures

Before the valid rerun, the first smoke gate checked session/tool health but failed to detect a missing reranker model. An initial 12-attempt cohort therefore lacked its intended treatment and was stopped; it remains in [setup-invalid-reranker](../experiments/final-retrieval/results/setup-invalid-reranker/), with the reason recorded. After fetching the pinned free FP32 model, a mandatory CPU backend probe demonstrated nonzero reranking and complete checked evidence before each phase. The repeated first three task IDs and invalid setup are disclosed rather than treated as independent observations. One interrupted setup attempt has only a token lower bound, so whole-execution token totals are lower bounds and no whole-execution tokens-per-success is claimed.

| Cohort | Attempts | Reported token sum | Complete telemetry? | Calls | Returned bytes | Task seconds |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| All valid main attempts | 70 | 3,040,969 | yes | 314 | 1,089,498 | 1136.0 |
| Unmatched B/C tail (included above) | 2 | 144,889 | yes | 17 | 49,158 | 39.1 |
| Invalid setup cohort | 12 | ≥ 499,996 | no | 58 | 190,974 | 151.8 |
| Whole execution | 82 | ≥ 3,540,965 | no | 372 | 1,280,472 | 1287.8 |

The two unmatched attempts both failed the frozen acceptance criterion and consumed 144,889 tokens. They remain in aggregate expenditure but are excluded from the matched comparison. Main failures are unaccepted declaration/module answers, not hidden zero-cost retries. Tool argument-validation errors are preserved in raw logs and counted as requests and returned bytes. Backend timing excludes schema failures that never entered a retrieval function. Some semantically plausible alternatives (for example the Galilean inclusion answer) fail the frozen accepted-name criterion; labels were not edited after observing responses.

[Audited analysis](../experiments/final-retrieval/results/agent/audited-analysis.json) and [raw sessions](../experiments/final-retrieval/results/agent/) preserve every main attempt. The offline audit checks raw final usage, fresh session IDs, exact model/effort/prompt/instructions, permitted tool names, absent native execution, authentication/overflow checks, response byte totals, packet budgets, complete signature/module/import/source identities and frozen acceptance. It verified 43 successful context responses and 367 complete declaration signatures. [Analysis code](../experiments/final-retrieval/agent_analysis.py) reproduces the matched cohort and ledger; the original pilot and its Claude compatibility investigation remain preserved in [the earlier report](subscription-agent-benchmark.md). A fresh read-only [Claude compatibility probe](../experiments/final-retrieval/results/claude-compatibility.json) found the installed CLI but `auth_method: none`, so Claude inference remained disabled. No authenticated Claude model or token accounting was tested; no alternate credential path was attempted.

## Context contract fixes and recommendation

The opt-in MCP context tools now budget the entire successful tool JSON text, including ranked hits, query, provenance and their own byte field. Required signatures are either complete or explicitly listed as unfit; required metadata that cannot fit raises an explicit error. Evidence checksums are mandatory even when ordinary lookup opens without full verification. The CLI can pass a checked graph for prerequisites independently of graph-assisted ranking. Missing evidence and incompatible revisions fail explicitly. Unicode and signature-preservation regressions cover these paths. The legacy single-packet CLI contract retains complete signatures on an impossibly small budget and now marks `budget_exceeded`; the shared MCP tools enforce a strict response budget.

Keep ordinary lookup and production defaults unchanged. Offer complete evidence as an opt-in agent interface, justified here by fewer source inspections, while requiring a larger independent study before asserting expenditure savings. Cross-encoding’s local latency needs a use-case-specific accuracy benefit. This isolated subscription experiment cannot support Frontier token, dollar or architecture claims.
