# Threat model

PhysRAG reads repositories it does not control, builds them, and hands what it finds to agents that act on it. This document says what can go wrong at each step, which control in [SPECIFICATION §9.1](../SPECIFICATION.md#91-required-controls) answers it, and whether that control exists yet.

**Status, 7 December 2026 (Stage 1).**
- **What exists:** the source registry and its validator, `physrag sources resolve`, the benchmark task generator and baseline A (`physrag benchmark`), the dense retrieval prototype (`physrag dense`), the lookup over its index (`physrag lookup`) and its servers for agents (`physrag mcp` and `physrag serve`), the update that keeps that index current (`physrag dense update`, run daily by a GitHub workflow), and CI.
- **What does not exist yet:** builders, extraction, publishing and a hosted service. Their threats are listed so each stage is built against them.

A control counts as **Built** only when a test shows it working, and that test is linked below. `tests/unit/test_threat_model.py` checks every link points to a real test.

## What is protected

1. **Hosts and credentials:** machines that run PhysRAG, deployment credentials, signing keys and CI tokens.
2. **The truth of published records.** Each record claims: this declaration, with this type, is in commit X of repository Y, in environment Z. Agents act on that claim.
3. **Agents' behaviour.** Text that PhysRAG returns must not steer the agents that read it.
4. **The trust configuration:** the source registry, policy modules, ADRs and release gates.
5. **Service:** the serving process and its last good snapshot.
6. **Queries:** what users and agents search for.

## Who might attack

- **Upstream repositories.** A contributor, a compromised maintainer account or a hostile fork. Any approved source can turn hostile. Tau Ceti, untrusted by policy, was removed from the registry on 8 December 2026 because the maintainer does not trust it, so PhysRAG no longer fetches, reads or indexes it. Physlib Alpha's `Mathematics/TauCeti` folder, namespace `TauCeti`, is left out of the index too. PhyslibFrontier is read from its GitHub mirror, `physlib-community/PhyslibFrontier_mirror`, through the same Git fetcher and registry checks as every source; only changes merged in its Gerrit reach the mirror.
- **Dependencies** named in a Lake manifest.
- **The network and hosting:** the Git host, a mirror, a CDN or a cache bucket.
- **Query senders** against a hosted deployment.
- **Contributors to PhysRAG.** Agents are maintainers but not trusted administrators (§9.2). This also covers PhysRAG's own dependencies and CI actions.

Out of scope:
- **Root on the hosting machine, and the maintainers' own accounts.** Account security, such as two-factor sign-in, is the defence there.
- **Mathematical correctness of indexed results** (§1.2, §4.3).
- **Licensing.** That belongs to the licence policy in D08.

## Trust boundaries

```mermaid
flowchart LR
  subgraph UN[Untrusted]
    R[Upstream Git repositories]
    Q[Queries]
  end
  FE[Fetcher<br/>network, no credentials]
  BU[Builder<br/>isolated: no network, no secrets]
  VA[Validator and publisher<br/>signing identity, runs no upstream code]
  SE[Server<br/>read-only snapshot files]
  AG[Consuming agents]
  MA[Maintainers<br/>registry, policies, ADRs]
  R -->|B1| FE -->|B2| BU -->|B3| VA -->|B4| SE -->|B5| AG
  Q -->|B5| SE
  MA -->|B6| FE
```

| Boundary | What crosses it | Rule |
| --- | --- | --- |
| B1 | Upstream bytes enter the fetcher | Read as data. Nothing upstream runs here. In Stage 1, `physrag sources resolve`, `physrag benchmark`, `physrag dense`, `physrag quality-sets` and `physrag quality-oracle` play the fetcher; `physrag dense update` also runs as a scheduled GitHub workflow. |
| B2 | Fetched sources enter the builder | The only place upstream code may run, and only in isolation. |
| B3 | Build and extraction output leaves the builder | Untrusted data: it came out of a box that ran upstream code. In Stage 1, `physrag overlay` reads Physlib City's declaration metadata, which City's CI extracted (T26), and `physrag graph build` reads City's declaration-graph releases and runs their reviewed reader (T27). |
| B4 | Validated snapshots reach the server | Immutable, checksummed and signed. In Stage 1, the scheduled rebuild's publish job publishes the lookup's index as a GitHub release, checksummed but not signed, and `physrag dense download` checks it before it goes live in a user's store. |
| B5 | Results reach agents; queries reach the server | Retrieved text is data, never instructions. Queries are bounded. In Stage 1, `physrag lookup`, `physrag mcp` and `physrag serve` cross it on the user's own machine: the MCP server talks over standard input and output only, and `physrag serve` listens on 127.0.0.1 unless told otherwise. |
| B6 | People and agents change PhysRAG's code and configuration | Reviewed pull requests; humans own trust settings. |

## Summary

| ID | Threat | Status |
| --- | --- | --- |
| T01 | Hostile Lake configuration | Built |
| T02 | Git transport abuse | Built |
| T03 | Hostile repository content at fetch | Built |
| T04 | Hostile names and text reaching terminals and reports | Built |
| T05 | Dependency substitution | Built |
| T06 | Unaudited or tampered Tau Ceti tags | Built |
| T07 | Rewritten upstream history | Partly built |
| T08 | Fetcher exhaustion | Partly built |
| T09 | Code execution during builds | Planned |
| T10 | Sandbox escape and crafted compiled files | Planned |
| T11 | Exfiltration from the builder | Planned |
| T12 | Tampered Lean toolchain | Planned |
| T13 | One package altering another package's records | Planned |
| T14 | Poisoned or incomplete extraction output | Planned |
| T15 | Publisher compromise and mixed snapshots | Partly built |
| T16 | Prompt injection through retrieved text | Partly built |
| T17 | Hostile queries | Partly built |
| T18 | Results shown as more trustworthy than they are | Planned |
| T19 | Leaked queries | Partly built |
| T20 | Unreviewed changes to trust settings or gates | Partly built |
| T21 | Untrusted pull requests reaching CI credentials | Built |
| T22 | Compromised PhysRAG dependency or CI action | Partly built |
| T23 | Malformed or hostile registry entries and benchmark files | Built |
| T24 | Leaked or tuned benchmarks | Partly built |
| T25 | Tampered or substituted model and index files | Partly built |
| T26 | Hostile or stale Physlib City metadata | Partly built |
| T27 | Hostile City graph bundle or substituted reader | Partly built |
| T28 | Evidence packets carry hostile or misleading upstream text | Partly built |

| T29 | Experimental agent accesses answers, unrelated retrieval, or metered inference | Partly built |

## Threats

Status is one of:
- **Built:** with tests linked.
- **Partly built.**
- **Planned:** with the stage that builds it.
- **Open:** needs a decision or action from a human.

### T01: Hostile Lake configuration

- **Boundary:** B1
- **Threat:** `lakefile.lean` is a Lean program. Evaluating it runs whatever it contains, on the machine that evaluates it.
- **Control:** never evaluated outside the builder. The resolver reads `lakefile.toml` as data and reports a `lakefile.lean` as needing the sandbox (§4.2, §9.1).
- **Status:** Built
- **Evidence:** `tests/unit/test_resolver.py::test_lean_lakefile_is_not_evaluated`, `tests/unit/test_resolver.py::test_resolve_command_reports_quarantine_and_lean_lakefiles`

### T02: Git transport abuse

- **Boundary:** B1
- **Threat:** attacks through how Git connects, rather than what it fetches:
  - a fetch redirected to another host;
  - a credential helper handing a token to a hostile server;
  - the user's Git configuration rewriting URLs;
  - transports such as `ext::` that run commands;
  - prompts that hang a job.
- **Control:** Git runs only through [`resolve/git.py`](../src/physrag/resolve/git.py), on every call:
  - https only, redirects refused;
  - no credential helpers, prompts or user configuration;
  - inherited `GIT_*` variables dropped.
- **Status:** Built
- **Evidence:** `tests/unit/test_git.py::test_every_call_refuses_redirects_credentials_and_other_transports`, `tests/unit/test_git.py::test_environment_drops_inherited_git_variables`
- **Residual:** the system Git configuration is kept, because some platforms keep TLS settings there. A machine whose system configuration is hostile is out of scope.

### T03: Hostile repository content at fetch

- **Boundary:** B1
- **Threat:** content that attacks the machine fetching it: hooks, filters, submodules and LFS run on checkout; symbolic links point outside the repository; huge files exhaust memory; malformed Git objects target Git itself.
- **Control:**
  - Bare clones, never checked out: partial clones for resolution and benchmark history, and full clones of single commits for baseline A.
  - `transfer.fsckObjects` checks every object received.
  - Files are read from Git objects, regular files only, under size caps. Baseline A skips links, submodules, files over 4 MiB and paths with unprintable characters, and records each file it skips.
  - `physrag quality-sets` reads four YAML files and the `API-map.md` files outside hidden folders, each at most 1 MiB and as UTF-8, and at most 1,000 maps. It stops at the first file it cannot read.
  - `physrag quality-oracle` reads only the names of the files at the index's commits, from the clones `physrag quality-sets` keeps, to find the folders that hold an `API-map.md`. It reads no file's contents.
- **Status:** Built
- **Evidence:** `tests/unit/test_git.py::test_large_files_and_non_files_are_refused`, `tests/unit/test_resolver.py::test_oversized_and_linked_files_are_refused`, `tests/unit/test_baseline_a.py::test_the_corpus_records_what_was_read_and_skipped`, `tests/unit/test_query_sets.py::test_a_missing_or_undecodable_file_fails`, `tests/unit/test_query_sets.py::test_api_maps_are_found_outside_hidden_folders`, `tests/unit/test_quality_oracle.py::test_physrag_quality_oracle_reads_no_upstream_file`

### T04: Hostile names and text reaching terminals and reports

- **Boundary:** B1, and later B5
- **Threat:** upstream text with terminal escape sequences, line breaks or bidirectional controls can rewrite what an operator sees, or forge a line such as `physlib: resolved`. The text can come from a package or library name, a manifest field, a commit subject, a file path, a declaration name or a Git error.
- **Control:**
  - Upstream names are validated as whole strings.
  - Problem messages quote upstream values with `repr`, which escapes control characters.
  - Git's error output is stripped of control characters.
  - Commit subjects, paths, declaration names and policy problems that benchmark files and output carry have every unprintable character replaced by a space, and are capped in length.
  - `physrag lookup` cleans names, statements and paths again as it prints them, so a changed index file cannot reach the terminal with control characters either.
  - `physrag quality-sets` collapses the whitespace of each query it builds and leaves out a query with any other control character, so the files it writes pass the known-answer checks of T23. Its errors are cleaned before they are printed.
- **Status:** Built
- **Evidence:** `tests/unit/test_lake.py::test_malformed_lakefiles_are_rejected`, `tests/unit/test_lake.py::test_malformed_manifests_are_rejected`, `tests/unit/test_git.py::test_git_errors_never_carry_control_characters`, `tests/unit/test_benchmark_tasks.py::test_upstream_subjects_are_cleaned_and_wordless_ones_never_repeat`, `tests/unit/test_benchmark_tasks.py::test_policy_failures_stop_generation`, `tests/unit/test_baseline_a.py::test_upstream_names_are_cleaned`, `tests/unit/test_lookup.py::test_names_and_paths_from_the_index_are_cleaned`, `tests/unit/test_quality.py::test_the_text_report_lists_tuning_queries_only`, `tests/unit/test_query_sets.py::test_a_query_keeps_usable_answers_in_one_library`
- **Note:** writing this model found two gaps, fixed in the same pull request:
  - `lakefile.toml` names were printed without validation.
  - Patterns written `^…$` accepted a trailing newline, because Python's `$` also matches before one.

### T05: Dependency substitution

- **Boundary:** B1
- **Threat:** a manifest points a dependency at a host PhysRAG does not trust, at a local path, or at a moving branch instead of a commit.
- **Control:**
  - Locked packages must be Git packages pinned to full commit SHAs.
  - Their URLs pass the same checks as registry URLs: https, an allowed host, no credentials. Git sees a URL only after these checks pass.
  - Path dependencies are refused (§4.2).
- **Status:** Built
- **Evidence:** `tests/unit/test_resolver.py::test_dependencies_on_other_hosts_are_refused`, `tests/unit/test_resolver.py::test_locked_commits_must_exist_upstream`, `tests/unit/test_lake.py::test_malformed_manifests_are_rejected`

### T06: Unaudited or tampered Tau Ceti tags

- **Boundary:** B1
- **Threat:** building Tau Ceti's unaudited `main`, or a tag that has been moved, renamed, forged by someone other than the audit app, or placed off the audited history.
- **Control:**
  - The `tauceti_security` policy (§9.1) admits only annotated, unmoved tags on `main`'s first-parent history, at or behind the audit cursor and after the bootstrap.
  - Snapshots must come from the audit app. Toolchain tags must match their `lean-toolchain`.
  - `main` is source text only.
  - Since 8 December 2026 Tau Ceti is not in the registry at all, so nothing fetches it. The policy stays in the code, and applies again only if a human adds Tau Ceti back (§9.2).
  - Physlib's registry entry excludes `PhyslibAlpha.Mathematics.TauCeti`, so no index reads that folder. An index built before the exclusion still holds its rows, and the lookup does not serve them.
- **Status:** Built
- **Evidence:** `tests/unit/test_registry_loader.py::test_committed_registry_matches_the_specification`, `tests/unit/test_dense_update.py::test_an_excluded_module_rebuilds_without_its_files`, `tests/unit/test_lookup.py::test_rows_the_registry_now_excludes_are_not_served`, `tests/unit/test_tauceti_policy.py::test_each_rule_refuses_its_tag`, `tests/unit/test_tauceti_policy.py::test_a_tag_that_moves_is_refused`, `tests/unit/test_tauceti_policy.py::test_cursor_off_the_mainline_makes_every_tag_ineligible`, `tests/unit/test_resolver.py::test_policy_selects_the_tag_that_is_built`
- **Residual:**
  - **Trust on first use.** The ledger catches a tag that moves after PhysRAG first sees it, not before. CI starts with an empty ledger on every run.
  - **Nightly checks not re-run.** The policy trusts the audit app's tag as the record that Tau Ceti's nightly checks passed.
  - **Tag type depends on Git.** A tag's target type relies on Git's `fsck` rejecting malformed tag objects.

### T07: Rewritten upstream history

- **Boundary:** B1
- **Threat:** an upstream force-push or deleted branch makes the indexed history disappear or change under PhysRAG.
- **Control:** resolution pins every source and dependency to full SHAs, and each environment ID covers them. In Stage 4: non-fast-forward changes force a conservative rebuild, and old snapshots keep their own SHAs (§8.2, §8.3).
- **Status:** Partly built (pinning built; rebuild rules in Stage 4)
- **Evidence:** `tests/unit/test_resolver.py::test_environment_id_follows_the_locked_revisions`

### T08: Fetcher exhaustion

- **Boundary:** B1
- **Threat:** an enormous repository, a slow remote or a huge manifest stalls or exhausts the fetcher.
- **Control:**
  - **Built:** Git timeouts, size caps on every file read, a cap on locked packages, and partial clones that skip file contents until needed. Benchmark history is fetched only from the day before the benchmark window. The one exception is the external reuse reference: its whole history is fetched, but as commits only, with no trees or file contents. Baseline A and the dense index stop at 1 GiB of Lean files in one source. Reading `@[to_additive]` attributes takes time linear in a file's length, and the table of names a source uses is capped. The scheduled rebuild stops after 340 minutes, and its runs queue rather than overlap.
  - **Stage 2:** per-source resource limits (§8.1).
- **Status:** Partly built
- **Evidence:** `tests/unit/test_workflows.py::test_scheduled_workflows_run_only_on_their_schedule_or_by_hand`, `tests/unit/test_workflows.py::test_the_watcher_watches_the_registered_frontier_and_runs_nothing`, `tests/unit/test_git.py::test_timeouts_are_reported`, `tests/unit/test_lake.py::test_manifest_package_count_is_capped`, `tests/unit/test_git.py::test_history_since_a_date_reaches_one_commit_further`, `tests/unit/test_git.py::test_whole_history_deepens_a_shallow_clone_even_for_a_held_commit`, `tests/unit/test_baseline_a.py::test_runs_that_cannot_proceed_are_refused`, `tests/unit/test_dense_additive.py::test_hostile_text_is_read_in_linear_time`, `tests/unit/test_dense_additive.py::test_the_table_of_used_names_is_capped`

### T09: Code execution during builds

- **Boundary:** B2
- **Threat:** building runs upstream code: tactics, other meta-code, initializers, native code and Lake scripts.
- **Control:** builds run only in isolated workers (§9.1):
  - disposable microVMs or hardened containers, non-root;
  - no network, no secrets, no host mounts;
  - a read-only base image, dropped capabilities;
  - CPU, memory, disk and time limits.

  No upstream build caches are used ([ADR 0002](adr/0002-upstream-build-caches.md), proposed).
- **Status:** Planned (Stage 2)
- **Evidence:** none yet

### T10: Sandbox escape and crafted compiled files

- **Boundary:** B2
- **Threat:** code escapes the sandbox, or a crafted `.olean` attacks Lean's loader directly. The Lean reference says importing libraries from a malicious attacker without protection can compromise the system ([Validating a Lean proof](https://lean-lang.org/doc/reference/4.35.0-rc1/ValidatingProofs/)).
- **Control:**
  - stronger isolation (microVMs) for external sources;
  - only PhysRAG's own build outputs are reused, checksummed when written and verified when read (ADR 0002, proposed);
  - the remaining risk is documented (§9.1).
- **Status:** Planned (Stage 2)
- **Evidence:** none yet

### T11: Exfiltration from the builder

- **Boundary:** B2
- **Threat:** code in a build reads secrets or sends data out.
- **Control:** builders get no secrets and no network. Tests must show that egress is blocked and that no secret reaches a build (§9.1).
- **Status:** Planned (Stage 2)
- **Evidence:** none yet

### T12: Tampered Lean toolchain

- **Boundary:** B2
- **Threat:** a modified Lean toolchain compiles everything else, so it can falsify every record.
- **Control:** toolchains are fetched in the controlled fetch step and verified before a builder uses them (§9.1). Stage 2 must decide what they are verified against, and record that decision.
- **Status:** Planned (Stage 2)
- **Evidence:** none yet

### T13: One package altering another package's records

- **Boundary:** B2 to B3
- **Threat:** code from one package rewrites the extracted records of a dependency built in the same sandbox. For example, Physlib's meta-code could change what PhysRAG records about Mathlib.
- **Control:** each package is extracted in its own job, whose closure holds only that package and its dependencies (§8.1). A package can then misdescribe only itself, and a shared dependency is extracted once from its own closure.
- **Status:** Planned (Stage 2)
- **Evidence:** none yet

### T14: Poisoned or incomplete extraction output

- **Boundary:** B3
- **Threat:** extraction output is malformed, inflated or missing records, by accident or on purpose.
- **Control:** builder output is treated as untrusted data:
  - it is validated against the schema and capped in size;
  - it is reconciled against an independent count of modules and declarations;
  - an incomplete extraction never advances the compatible snapshot (§4.4, §8.3).
- **Status:** Planned (Stage 2)
- **Evidence:** none yet

### T15: Publisher compromise and mixed snapshots

- **Boundary:** B4
- **Threat:**
  - a compromised publisher signs bad data;
  - a stale worker replaces a newer snapshot;
  - a query sees half of one snapshot and half of another.
- **Control:**
  - **Built, for the lookup's index store:**
    - A new index is written beside the live one, opened with every file's digest checked, and checked against the lookup order before it goes live. An update that stops early, or an index that fails its check, leaves the live index in place.
    - `current.json`, which names the live index, is replaced in one step (`os.replace`), so a reader opens the old index or the new one, never a mix. Each lookup opens one index and answers from it alone.
    - One update runs at a time, under a lock file.
  - **Built, for the published index:**
    - The scheduled rebuild publishes only an index that `physrag dense package` has opened with every digest checked, whose model this version pins and whose rows fit the lookup order, and whose sources are all in the registry.
    - Publishing is a separate job with its own token, the only one in any workflow that can write. It runs only after the rebuild job made a new index on the default branch, and only while a maintainer has set the repository variable `PUBLISH_INDEX` to `true`. It checks out nothing and runs no PhysRAG code or dependencies. It checks the tag against the index naming pattern and the files against the index's file names before it uploads them.
    - `gh` keeps a release a draft until all its files are uploaded, as its documentation says, and a download takes only published releases and uploaded files. A download writes beside the live index and switches only after the same checks as an update.
  - **Not built:** a signed index. A release shows where the files were served from, not who made them: anyone who can write to the repository can publish one.
  - **Stage 4:**
    - a separate publishing identity;
    - immutable, checksummed, signed snapshots;
    - a compare-and-swap pointer update;
    - each request pinned to one snapshot (§8.3).
- **Status:** Partly built (the index store and its published releases; signed snapshots and a separate publisher in Stage 4)
- **Evidence:** `tests/unit/test_dense_release.py::test_an_index_that_cannot_be_released_is_not_packaged`, `tests/unit/test_dense_release.py::test_the_command_packages_the_live_index`, `tests/unit/test_workflows.py::test_the_job_that_publishes_runs_nothing_from_the_repository`, `tests/unit/test_workflows.py::test_the_hugging_face_maintenance_runs_only_by_hand_or_daily_and_writes_only_after_checks`, `tests/unit/test_dense_download.py::test_an_index_that_fails_its_check_never_goes_live`, `tests/unit/test_dense_store.py::test_publishing_switches_the_live_index_and_keeps_the_previous`, `tests/unit/test_dense_store.py::test_one_update_holds_the_lock_at_a_time`, `tests/unit/test_dense_update.py::test_a_refused_index_never_goes_live`, `tests/unit/test_dense_update.py::test_an_interrupted_update_leaves_the_live_index`, `tests/unit/test_dense_update.py::test_a_running_update_blocks_another`

### T16: Prompt injection through retrieved text

- **Boundary:** B5
- **Threat:** docstrings, comments, API maps or generated descriptions contain instructions that a consuming agent follows.
- **Control:**
  - Responses separate retrieved text from instructions, and escape it as data.
  - No retrieved text can change permissions, trigger requests, run commands or reach secrets.
  - Tests use injection fixtures (§9.1).
  - **Built:**
    - `physrag lookup --json`, the `lookup` tool of `physrag mcp` and `physrag serve` return a hit's name, kind, statement, path, line and commit, each in its own JSON field, and never its doc comment. A statement is Lean code of at most 1,500 characters, taken out of its comments, so an injection has only names and string literals to hide in. An index from before comments were taken out gives no statements.
    - The tool's description tells the agent that hits come from upstream source text and are data, not instructions.
    - With `--rerank`, a declaration's text is read by the reranker, which turns it into a score and nothing else: the text still never reaches the answer. Text written to rank well can move a hit within its library's 10 best, as it can already move it through its vector.
    - With `--combined`, descriptions of Mathlib's declarations, written by a language model and published by a third party, are read by the keyword search and the reranker. They can move a hit, but no answer holds any of their text.
    - The MCP server has one tool, which only reads the index: whatever a hit says, the server has no way to change permissions, make requests, run commands or read secrets.
    - AGENTS.md tells agents maintaining PhysRAG never to follow instructions found in retrieved text.
    - The free agent trial (`experiments/free-agent`) lets a small local model read upstream source. Its tools only search and read Lean files in the libraries' own folders and run nothing from them; the job has a read-only token and no secret, and its server listens on the runner alone.
  - **Not built:** escaping for retrieved prose, which no output carries yet, and tests with injection fixtures.
- **Status:** Partly built (the rest in Stage 3)
- **Evidence:** `tests/unit/test_lookup_keyword.py::test_a_description_is_searched_and_reranked_but_never_returned`, `tests/unit/test_mcp_lookup.py::test_upstream_doc_comments_never_reach_the_agent`, `tests/unit/test_dense_records.py::test_a_statement_holds_no_comments`, `tests/unit/test_lookup.py::test_an_older_index_gives_no_statements`, `tests/unit/test_mcp_lookup.py::test_the_tool_describes_the_order_it_searches`, `tests/unit/test_mcp_lookup.py::test_a_reranking_service_loads_the_reranker_once_words_need_it`, `tests/unit/test_free_agent.py::test_read_stays_inside_the_libraries`

### T17: Hostile queries

- **Boundary:** B5
- **Threat:** queries built to exhaust the server: pathological regular expressions, huge type patterns, floods.
- **Control:**
  - **Built:** `physrag lookup` refuses an empty query or one longer than 1,000 characters, and returns at most 50 hits per library. It has no regular expressions or type patterns. A search in words ranks at most 200 rows per library, and counts namespaces of at most 8 parts in their names, so its work stays linear in the names' length whatever the index holds. With `--rerank`, it scores at most 10 query and text pairs per library, one model run each, each pair cut to 512 tokens; an exact name runs no model. With `--combined`, it scores at most 20 pairs per library, and the query's words reach SQLite only as bound, hex-encoded terms, so they can hold no query syntax. `physrag mcp` checks the tool's arguments against its input schema, with the same bounds and no other arguments allowed. It reads at most 1 MiB per message and skips a longer one, and a tool that fails is answered with an error, without stopping the server. `physrag serve` checks the same schema. It reads a body only if it is `application/json` with a `Content-Length` of at most 64 KiB, gives up on a client silent for 30 seconds, answers one lookup at a time, and answers a failed lookup with its error's type alone.
  - **Not built:** bounded regex and type queries, query timeouts, rate limits, and authentication on hosted deployments (§9.1).
- **Status:** Partly built (the rest in Stages 3 and 4)
- **Evidence:** `tests/unit/test_lookup.py::test_bad_queries_are_refused`, `tests/unit/test_lookup.py::test_hits_per_library_are_bounded`, `tests/unit/test_lookup.py::test_a_namespace_gains_from_the_hits_inside_it`, `tests/unit/test_lookup.py::test_hits_are_chosen_from_the_nearest_candidates`, `tests/unit/test_lookup.py::test_the_reranker_reads_the_best_ten_however_few_are_shown`, `tests/unit/test_lookup.py::test_an_exact_name_is_never_reranked`, `tests/unit/test_lookup_keyword.py::test_a_query_is_never_read_as_query_syntax`, `tests/unit/test_lookup_keyword.py::test_a_combined_search_finds_and_reorders_keyword_hits`, `tests/unit/test_dense_rerank.py::test_a_long_pair_is_cut_from_the_longer_text_first`, `tests/unit/test_mcp_lookup.py::test_bad_arguments_are_tool_errors_an_agent_can_read`, `tests/unit/test_mcp_protocol.py::test_an_oversized_message_is_refused_and_skipped`, `tests/unit/test_mcp_protocol.py::test_a_failing_tool_does_not_stop_the_server_or_leak_its_message`, `tests/unit/test_serve.py::test_only_json_of_a_known_size_is_read`, `tests/unit/test_serve.py::test_bad_requests_are_refused_with_a_reason`, `tests/unit/test_serve.py::test_a_failing_lookup_does_not_stop_the_server_or_leak_its_message`

### T18: Results shown as more trustworthy than they are

- **Boundary:** B5
- **Threat:** a result looks like a checked proof when it rests on an axiom, `sorry`, or native evaluation. The Lean reference notes that Lean's external checkers cannot check native evaluation.
- **Control:**
  - Trust indicators record axioms, `sorryAx` and native evaluation.
  - Unknown is never reported as clean.
  - Extraction is not presented as proof (§4.3).
- **Status:** Planned (Stages 2 and 3)
- **Evidence:** none yet

### T19: Leaked queries

- **Boundary:** B5
- **Threat:** private queries or source contents end up in logs or telemetry.
- **Control:** full queries are not logged by default. Telemetry is opt-in, aggregate and time-limited (§9.1, §11.3).
  - **Built:** `physrag mcp` logs nothing about queries. Its standard output carries only protocol replies, anything printed while it serves goes to standard error, and it opens no network port. `physrag serve` logs nothing about requests and takes queries only in request bodies, never in URLs. It listens on this machine only, unless `--host` says otherwise, and then it warns. PhysRAG has no telemetry.
  - **Built:** one experiment (`experiments/fresh-queries`) sends queries to another service, LeanExplore's public search. They are queries of a public set, written by a model for the purpose. It is also asked which declarations some public Mathlib files hold. The answers sought aren't sent, and nothing else in PhysRAG sends a query anywhere.
  - **Not built:** logging and telemetry rules for a hosted service, which does not exist yet.
- **Status:** Partly built (hosted deployments in Stages 3 and 4)
- **Evidence:** `tests/unit/test_mcp_lookup.py::test_physrag_mcp_serves_the_lookup`, `tests/unit/test_mcp_lookup.py::test_printing_while_serving_never_reaches_the_protocol`, `tests/unit/test_serve.py::test_serving_logs_nothing_about_requests`, `tests/unit/test_serve.py::test_physrag_serve_warns_when_other_machines_can_reach_it`, `tests/unit/test_fresh_queries.py::test_only_the_public_query_is_sent`

### T20: Unreviewed changes to trust settings or gates

- **Boundary:** B6
- **Threat:** a pull request from a person or an agent weakens a trust setting, a policy, a test gate or a security check, and lands without independent review.
- **Control:**
  - A repository ruleset protects `main`, with no one allowed to bypass it:
    - every change goes through a pull request with one approving review;
    - the `Checks (ubuntu-latest)` and `Checks (windows-latest)` CI jobs must pass;
    - the branch cannot be deleted or force-pushed.

    Read back with `gh api` on 4 December 2026.
  - Agents push branches and open pull requests as the GitHub App `physrag[bot]`. GitHub does not let an author approve its own pull request, so every agent change needs a person's approval. The app cannot change workflow files; a person pushes those.
  - Changes to trust, policy, schemas and benchmarks need independent human review (pull request template, AGENTS.md), with no self-merge (§9.2).
  - The registry validator refuses unknown policies and policies applied to the wrong repository.
- **Status:** Partly built. GitHub enforces the ruleset, but it lives in the repository's settings, outside this repository, and no test here checks it.
- **Evidence:** `tests/unit/test_registry_checks.py::test_policy_must_be_known`, `tests/unit/test_registry_checks.py::test_policy_applies_only_to_its_repository`
- **Residual:**
  - **An approval survives later pushes.** The ruleset neither dismisses an approval when commits are pushed after it nor requires approval of the last push, so commits added after an approval can be merged unreviewed. Either setting closes this.
  - **An admin can change the ruleset.** GitHub's audit log records it.
  - **The maintainer's admin login stays signed in** on the machine where agents work. AGENTS.md forbids an agent from using it to approve, merge or push, but nothing enforces that.
  - **The app's private key.** Whoever holds it can act as `physrag[bot]`, with the app's permissions.

### T21: Untrusted pull requests reaching CI credentials

- **Boundary:** B6
- **Threat:** code in a pull request runs in CI with a token that can write to the repository, or reads secrets.
- **Control:**
  - Workflows use the `pull_request` trigger, never `pull_request_target` or `workflow_run`.
  - The token is read-only, and checkout does not keep it. The one exception is the rebuild's publish job, which can write repository contents to make releases. It runs only in the scheduled workflow, only on the default branch and only while a maintainer has turned it on, and checks out and runs nothing from the repository (T15). The other is the Frontier watcher (`watch-frontier.yml`), whose token can start workflows so that it can start the rebuild and its own next run. It runs only on its schedule, by hand or from its own previous run, checks out nothing, runs only `git ls-remote`, `gh` and `jq`, and starts only `rebuild.yml` and `watch-frontier.yml`. The Hugging Face measurement (`hf-upload-measure.yml`, started by hand only) can ask GitHub for an identity token (`id-token: write`), which the locked `hf` client exchanges for a Hugging Face token that lasts an hour and can write only to the one dataset whose Trusted Publisher names this repository, branch and workflow; no Hugging Face token is stored. It checks every downloaded file against its manifest's SHA-256 before uploading. The rebuild's `publish-hf` job does the same for the dataset `RithwikR/physrag-index`, under the publish job's conditions, running only the locked `hf` client on the files the rebuild job packaged and checked. Its `republish-hf` job, started by hand, gets the same token. It takes the index named by its one input, which reaches the script only through the environment and must be an `index-NAME` tag, from that GitHub release or the dataset's earlier commit, checks every file against the manifest's SHA-256, and runs only the locked `hf` client, `gh`, `curl` and `jq`. Its `stable-hf` job gets the same token only after the read-only `health-hf` job passed, and runs only the locked `huggingface_hub`, isolated from the checkout, to tag and squash. `health-hf` runs PhysRAG with a read-only token.
  - No workflow uses secrets (§11.2).
  - A scheduled workflow, such as the rebuild of the lookup's index, runs only on its schedule or by hand, never for a pull request or a push, so it runs only merged code. The Actions cache it reads can be written only by runs on the default branch: GitHub scopes a pull request's cache entries to that pull request.
- **Status:** Built
- **Evidence:** `tests/unit/test_workflows.py::test_the_job_that_publishes_runs_nothing_from_the_repository`, `tests/unit/test_workflows.py::test_scheduled_workflows_run_only_on_their_schedule_or_by_hand`, `tests/unit/test_workflows.py::test_pull_requests_never_run_with_privileged_triggers`, `tests/unit/test_workflows.py::test_the_token_is_read_only`, `tests/unit/test_workflows.py::test_checkout_does_not_keep_credentials`, `tests/unit/test_workflows.py::test_workflows_use_no_secrets`

### T22: Compromised PhysRAG dependency or CI action

- **Boundary:** B6
- **Threat:** a malicious release of a Python package or a GitHub Action that PhysRAG uses.
- **Control:**
  - **Built:** Python dependencies are locked with hashes in `uv.lock`, and actions are pinned by commit SHA.
  - **Stage 4:** vulnerability scans, an SBOM and review of dependency updates (§9.1).
- **Status:** Partly built
- **Evidence:** `tests/unit/test_workflows.py::test_actions_are_pinned_by_commit`

### T23: Malformed or hostile registry entries and benchmark files

- **Boundary:** B6
- **Threat:** a registry entry carries credentials in a URL, escapes the repository with a path, names an unknown policy, hides control characters, or uses YAML tricks such as aliases and duplicate keys. Benchmark rules, query sets, reuse labels, task manifests and the lookup order can carry the same tricks. So can the upstream lists that `physrag quality-sets` reads, which nobody here reviews.
- **Control:** one strict reader loads all of them:
  - YAML with no aliases or duplicate keys, and dates kept as text. A document nested too deeply for the reader is refused. Upstream lists whose keys are numbers are read with each key kept as its text, under the same rules;
  - JSON with no duplicate keys and no `NaN`;
  - a size cap;
  - no control characters in any field;
  - the JSON Schema;
  - cross-field checks: URLs, paths and policies in the registry; splits, dates, patterns and the external reuse sources in the rules; one label per task, and modules exactly when relevant, in reuse labels; IDs, ranks, splits and reuse entries in a manifest; in the lookup order, unique library IDs, and every registered root of an enabled source in exactly one library.
- **Status:** Built
- **Evidence:** `tests/unit/test_lookup_order.py::test_every_problem_is_reported`, `tests/unit/test_registry_loader.py::test_unsafe_or_malformed_yaml_is_rejected`, `tests/unit/test_registry_loader.py::test_control_characters_are_rejected_in_every_field`, `tests/unit/test_registry_checks.py::test_unsafe_urls_are_rejected`, `tests/unit/test_registry_checks.py::test_document_globs_cannot_leave_the_repository`, `tests/unit/test_documents.py::test_json_is_strict`, `tests/unit/test_benchmark_rules.py::test_cross_field_rules`, `tests/unit/test_benchmark_labels.py::test_cross_field_rules`, `tests/unit/test_benchmark_tasks.py::test_inconsistent_manifests_are_refused`, `tests/unit/test_benchmark_reuse.py::test_inconsistent_reuse_tasks_are_refused`, `tests/unit/test_quality.py::test_every_problem_is_listed`, `tests/unit/test_quality.py::test_files_over_the_size_limit_are_refused`, `tests/unit/test_documents.py::test_keys_kept_as_written_are_still_strict`, `tests/unit/test_documents.py::test_yaml_nested_too_deeply_is_refused`, `tests/unit/test_query_sets.py::test_lists_must_be_mappings_of_valid_yaml`

### T24: Leaked or tuned benchmarks

- **Boundary:** B6
- **Threat:** the benchmark that gates a release stops measuring what it claims, and a weak release passes (§10.1, §10.3):
  - tasks or queries are chosen or changed after results are seen;
  - external reuse labels are chosen to suit a result: a task that does badly is left unlabelled or labelled not relevant;
  - a test task, or a near duplicate of it, also sits in the training or development split;
  - a model under test has already seen the test changes.
- **Control:**
  - **Built:**
    - Selection rules are committed before any result exists. A manifest records the digest and status of the rules it was drawn under, and one drawn under proposed rules is labelled a draft. Only a maintainer freezes rules (§9.2).
    - Splits follow the date each change landed, and cannot overlap.
    - Tasks are drawn in a seeded order. Drawing more only adds tasks, and pinned heads reproduce a manifest byte for byte.
    - A change whose subject repeats an earlier change's, in any source, is excluded, so a change landed twice cannot cross splits. Reverted changes are excluded.
    - An exclusion after the draw is recorded with a reason and a date.
    - The lookup's query sets are built by code from lists that others wrote, so no query is chosen by hand. A build at the same commits and index gives the same bytes, and each file records its commit and index. Their rules are proposed, like the selection rules.
    - External reuse candidates are a seeded share of Physlib's eligible tasks, set aside from the physics draw, so the share is fixed before any label exists. They are drawn in seeded order, and the draw stops at the first one with no label. A task cannot be skipped by leaving it unlabelled, and labelling ahead of the queue changes nothing until the gap is filled. Every label, relevant or not, records who labelled it and when. A label that names no labellable task is reported.
    - The training pilots (`experiments/leanexplore-bench`) leave out every declaration that is an answer, of any grade, to a development or test query of LeanExplore Bench. So do the learned ranker's training questions, which also leave out the held-out half of the lookup's query sets. Near copies of an answer, such as its additive twin, are not left out.
    - The new query set (`experiments/fresh-queries`) leaves out those declarations too, and every answer in PhysRAG's own earlier query sets. A query that names its answer is refused. The run fixes the set before any search tool is asked.
  - **Not built:** near-duplicate checks for queries, pooled judging, recording model versions and training cutoffs, a check that each reuse label predates every result, a second labeller for reuse labels, and the evaluation runner's check that a frozen manifest matches the committed rules.
- **Status:** Partly built
- **Evidence:** `tests/unit/test_training_pilot.py::test_answers_of_the_benchmark_are_not_trained_on`, `tests/unit/test_fresh_queries.py::test_a_query_that_gives_the_name_away_is_refused`, `tests/unit/test_training_pilot.py::test_the_ranker_trains_on_no_answer_of_the_benchmark`, `tests/unit/test_benchmark_rules.py::test_committed_rules_are_valid_and_proposed`, `tests/unit/test_benchmark_tasks.py::test_each_commit_is_excluded_by_the_first_rule_it_fails`, `tests/unit/test_benchmark_tasks.py::test_drawing_more_extends_the_list`, `tests/unit/test_cli_benchmark.py::test_pinned_heads_reproduce_the_manifest_byte_for_byte`, `tests/unit/test_benchmark_reuse.py::test_set_aside_tasks_leave_their_own_category`, `tests/unit/test_benchmark_reuse.py::test_the_reuse_draw_stops_at_the_first_unlabelled_task`, `tests/unit/test_benchmark_reuse.py::test_labels_are_followed_in_order`, `tests/unit/test_benchmark_reuse.py::test_labels_that_name_no_labellable_task_are_reported`, `tests/unit/test_query_sets.py::test_building_again_gives_the_same_bytes`

### T25: Tampered or substituted model and index files

- **Boundary:** B1
- **Threat:** the dense prototype (`physrag dense`) downloads embedding models, and the lookup's reranker, from the Hugging Face hub and keeps indexes on disk. A model file can be swapped on the hub, on a CDN or in the local cache:
  - a pickled checkpoint runs code when it is loaded;
  - an ONNX graph names external data files, to read files from disk into the model;
  - a download never ends and fills the disk;
  - changed weights steer rankings, for example by putting a chosen declaration first for some queries.

  An index file can also be swapped, to run code when it is opened or to return results that no model produced. `physrag dense download` fetches a whole index from a commit of a Hugging Face dataset (ADR 0009) or from a GitHub release, where a file or the list of files can be changed, or the download can be made endless.
- **Control:**
  - **Built:**
    - A model, embedding or re-ranking, is admitted only as files pinned in `src/physrag/dense/models.py`: a full revision of its repository, and the size and SHA-256 of an ONNX graph and a `tokenizer.json`. No pickle, no Python from the model's repository and no remote code.
    - Downloads use HTTPS and follow redirects only to HTTPS. A download stops as soon as it passes its pinned size, and it is moved into place only once its digest matches.
    - Each load reads the file, checks its digest, and builds the tokenizer and the ONNX session from those same bytes. A file changed after the check is never used, and a graph loaded from bytes cannot pull in external data files. Only ONNX Runtime's CPU provider runs.
    - The descriptions that `--combined` reads are pinned, fetched and checked like a model's files, and parsed as JSON from the bytes that were checked.
    - The ranked lookup's larger model, Qwen3-Embedding-0.6B's 8-bit ONNX export, is pinned and loaded like the others. Its graph is one file, loaded from checked bytes. Exported for generation, it is given positions and an empty cache, and only its last hidden state is read.
    - The ranked lookup's trees are read from a folder the user names (`--ranked DIR`), in LightGBM's text format, which holds numbers and no code. A folder that does not name the format this version reads is refused, and so are trees that read a signal the lookup does not compute. The default trees, `ranked-trees`, are the Hugging Face model `RithwikR/physrag-ranked-trees` at one commit, fetched like a model: HTTPS only, each file pinned by size and SHA-256 in `src/physrag/dense/models.py`. Trees from any other folder are trusted only as far as the user trusts that folder. The lookup chooses them only when they are fetched and the live index holds the larger model's vectors (`tests/unit/test_ranked_default.py`).
    - An index's use counts and larger model's vectors are opened like its other arrays, with `allow_pickle=False` and their shapes checked against the manifest, and with `--verify` their digests. A download accepts them as index files. `physrag dense update --large-seed` copies a seed's vectors only by the SHA-256 of the exact text they stand for.
    - An index records the model's fingerprint, and search refuses an index built with a model this version does not pin.
    - An index is opened with `allow_pickle=False`, strict JSON and size caps, and its shape, row count and source rows are checked against its manifest. `--verify` also checks the digests of its vectors, text digests and records, and of its texts and their offsets if it has them. The offsets are always checked to rise and to cover the texts file exactly, and each text the reranker reads is checked against its row's text digest.
    - `physrag dense update` opens the live index and the new one with every digest checked, and copies vectors only from an index made with the same model, representation and token limit.
    - A store's `current.json` is read with strict JSON and a size cap, and may only name directories in the store, by the store's own naming pattern.
    - In the scheduled rebuild, model files restored from the Actions cache are checked against their pinned digests, as a download is. A store restored from the cache is checked against its own manifest, which shows it is whole but not who made it; only runs on the default branch can write that cache (T21).
    - `physrag dense download` reads release assets only at the repository's own release URLs, over HTTPS, and only the manifest and the index's files, which are named in advance. The release list, the manifest, each file and the whole index have size caps, and a download stops as soon as it passes the size the release lists. The manifest must describe a dense index this version reads, name only index files, give each one's SHA-256 and match its own digest. Each file is kept only if its size and SHA-256 match, and the index is then opened as above, with every digest checked. A failed download leaves no partial directory and the live index in place.
    - The free agent trial's language models and the llama.cpp program that runs them are checked against SHA-256 digests pinned in its workflow before use. They run only on a disposable GitHub runner.
    - So are the weights, training data, llama.cpp program and its converter that the reranking and training experiments (`experiments/leanexplore-bench`) fetch. Weights are safetensors or converted from them, never a pickle. The converter is Python from llama.cpp's repository, at a pinned commit and digest. The models these experiments make are workflow artifacts, deleted within 7 days; PhysRAG neither releases nor loads them.
  - **Not built:** a check that a model's weights are benign. A pinned digest fixes which weights run, not what they do; the evaluation harness (Stage 3) measures ranking quality on held-out tasks. A signed index is Stage 3 work under T15: a published index's digests show it is whole, not who made it.
- **Status:** Partly built
- **Evidence:** `tests/unit/test_workflows.py::test_downloads_are_checked_against_a_digest`, `tests/unit/test_dense_models.py::test_every_model_is_pinned_to_checked_files`, `tests/unit/test_dense_embed.py::test_a_generation_export_gets_positions_an_empty_cache_and_returns_only_states`, `tests/unit/test_lookup_ranker.py::test_trees_of_another_format_or_missing_columns_are_refused`, `tests/unit/test_dense_index.py::test_the_larger_models_vectors_are_built_copied_and_searched`, `tests/unit/test_dense_models.py::test_wrong_downloads_are_refused_and_never_kept`, `tests/unit/test_dense_models.py::test_read_verified_checks_size_and_digest`, `tests/unit/test_dense_models.py::test_only_https_is_opened_or_followed`, `tests/unit/test_dense_embed.py::test_load_builds_from_checked_bytes_on_the_cpu`, `tests/unit/test_dense_rerank.py::test_the_reranker_is_pinned_to_checked_files`, `tests/unit/test_lookup_keyword.py::test_the_descriptions_are_pinned_to_a_checked_file`, `tests/unit/test_lookup_keyword.py::test_missing_or_changed_descriptions_stop_the_search`, `tests/unit/test_dense_rerank.py::test_load_builds_from_checked_bytes_on_the_cpu`, `tests/unit/test_dense_index.py::test_a_damaged_text_is_caught_when_read`, `tests/unit/test_cli_dense.py::test_search_reports_index_and_model_errors`, `tests/unit/test_dense_index.py::test_damaged_indexes_are_refused`, `tests/unit/test_dense_index.py::test_verify_catches_changed_files`, `tests/unit/test_dense_index.py::test_vectors_from_another_model_or_setting_are_not_reused`, `tests/unit/test_dense_update.py::test_a_damaged_live_index_stops_the_update`, `tests/unit/test_dense_store.py::test_a_damaged_pointer_is_refused`, `tests/unit/test_dense_download.py::test_tampered_releases_are_refused_and_the_live_index_kept`, `tests/unit/test_dense_download.py::test_a_malformed_listing_is_refused`, `tests/unit/test_dense_download.py::test_releases_past_the_size_caps_are_refused`, `tests/unit/test_dense_download.py::test_a_file_the_release_lacks_is_refused`, `tests/unit/test_dense_download.py::test_the_command_refuses_an_index_this_version_cannot_use`, `tests/unit/test_free_agent.py::test_every_download_is_pinned`

### T26: Hostile or stale Physlib City metadata

- **Boundary:** B3
- **Threat:** `physrag overlay` reads Physlib City's `native-full-evidence` artifact. City's CI made it by building Physlib with `lake`, after `lake exe cache get` downloaded Mathlib's build cache: a build that [ADR 0002](adr/0002-upstream-build-caches.md), as proposed, does not allow for PhysRAG's own records. The artifact can be:
  - malformed or oversized;
  - swapped after the run;
  - built from another Physlib revision than the index's;
  - crafted, with counts that lift chosen Mathlib declarations in the ranking.
- **Control:**
  - **Built:**
    - PhysRAG never fetches or runs the artifact. The maintainer chooses a run, downloads it and extracts it; on 9 December 2026 they chose to use City's data only as an optional ranking signal.
    - `physrag overlay` parses the artifact as JSON only, with caps:
      - 1 GiB on `native.jsonl`;
      - 4 MiB on each of its lines;
      - 64 KiB on `native.sha256` and `provenance.json`.
    - Every record and reference is checked field by field. An unknown root, a declaration listed twice, or a Mathlib declaration placed in two modules stops it.
    - `native.jsonl` must match the SHA-256 in `native.sha256`, and the revisions in `provenance.json` must be full commit hashes.
    - An overlay file is read back with a 64 MiB cap and strict checks of its structure and counts.
    - Only `physrag quality --overlay` uses an overlay, and only with an index that holds Physlib at the overlay's revision. A row's lift is at most 0.01, and it is added only when the lookup orders a library's best 200 candidates. So an overlay can reorder candidates, but never add or remove one, and an exact name is answered before any ranking.
  - **Not built:** proof of who made the artifact. Its checksum comes from the same run, so it shows the file is whole, not that City made it.
- **Status:** Partly built
- **Evidence:** `tests/unit/test_lookup_overlay.py::test_a_bad_artifact_is_refused`, `tests/unit/test_lookup_overlay.py::test_sizes_are_bounded`, `tests/unit/test_lookup_overlay.py::test_a_bad_overlay_is_refused`, `tests/unit/test_lookup_overlay.py::test_an_overlay_that_does_not_fit_the_index_is_refused`, `tests/unit/test_lookup_overlay.py::test_the_lift_is_bounded_by_the_weight`, `tests/unit/test_lookup_overlay.py::test_the_lookup_orders_its_candidates_with_the_prior`, `tests/unit/test_lookup_overlay.py::test_physrag_quality_refuses_an_overlay_that_does_not_fit`

### T27: Hostile City graph bundle or substituted reader

- **Boundary:** B3
- **Threat:** `physrag graph build` reads a Physlib City declaration-graph release: about 12 GB of JSON shards, `bundle.json`, `modules.json` and City's reader, `sdk/physrag_artifacts.py`, which PhysRAG imports and runs to read the shards. City's CI made the release by building Mathlib and Physlib with `lake` in its own isolated workers. The release can be:
  - malformed, oversized, or with paths that escape its directory;
  - swapped after publication, or carry a changed reader that runs arbitrary code when imported;
  - built from other revisions than the index's, or mix Physlib's own Mathlib with the indexed Mathlib;
  - crafted, with edges that pull chosen declarations into a walk;
  - include declarations of a module the registry excludes, such as Physlib Alpha's Tau Ceti folder.
- **Control:**
  - **Built:**
    - PhysRAG never fetches a release. The maintainer chooses one; on 10 December 2026 they approved downloading the frozen v1 release, checked with `sha256sum -c SHA256SUMS`.
    - City's reader is imported only if its SHA-256 is one of `REVIEWED_READERS`, versions that were read before use, and every library of the bundle must carry the same bytes. A changed reader stops the build before any of it runs.
    - The reader checks each shard's size (256 MiB at most), SHA-256, provenance and module coverage before yielding it, and the totals after the last. `bundle.json` is capped at 8 MiB and `modules.json` at 256 MiB; their paths must stay inside the bundle's directory.
    - The importer checks names, modules and reference kinds field by field, refuses names with line breaks or over 4096 bytes, and leaves out every declaration of a module the registry excludes, with every edge to or from it.
    - Nodes are (environment, exact name). A reference into a dependency at another revision leads to a node of that dependency, never to the bundle's library of the same name; matching such nodes by name is a separate, labelled heuristic.
    - A saved graph is written to a staging directory and renamed only when complete. Loading checks every file's SHA-256 against its manifest, the manifest against its digest, and the arrays' shapes and ranges, so a graph that fails is never used.
    - `physrag graph check --index` joins rows to nodes only when the index and the graph hold the same revision of each source, and by exact name only.
    - Walks have fixed limits on depth, nodes and, optionally, degree, and return the same nodes on every run.
    - Only `physrag quality --graph` ranks with a graph, and it refuses one that doesn't hold every source of the index at the index's revision. The ranking adds at most 200 candidates a library and lifts a row by at most 0.03, so crafted edges can reorder hits but can't remove any. An exact name is answered before any ranking.
  - **Not built:** proof of who made the release. Its checksums come from the same workflow, so they show the files are whole, not that City made them. Ordinary CLI, MCP and HTTP ranking does not read a graph; opt-in MCP context may use a revision-checked graph for evidence prerequisites.
- **Status:** Partly built
- **Evidence:** `tests/unit/test_graph.py::test_an_unreviewed_reader_is_never_run`, `tests/unit/test_graph.py::test_every_library_must_carry_the_same_reader`, `tests/unit/test_graph.py::test_malformed_bundles_are_refused`, `tests/unit/test_graph.py::test_shard_errors_found_by_the_reader_are_refused`, `tests/unit/test_graph.py::test_malformed_declarations_are_refused`, `tests/unit/test_graph.py::test_excluded_modules_leave_no_trace`, `tests/unit/test_graph.py::test_references_into_another_mathlib_stay_apart`, `tests/unit/test_graph.py::test_a_saved_graph_is_checked_before_use`, `tests/unit/test_graph.py::test_inconsistent_arrays_are_refused`, `tests/unit/test_graph.py::test_a_graph_of_other_revisions_is_not_joined`, `tests/unit/test_graph.py::test_walks_are_bounded_and_deterministic`, `tests/unit/test_graph_rank.py::test_reached_rows_outside_the_candidates_join_them`, `tests/unit/test_graph_rank.py::test_a_graph_of_other_revisions_is_refused`, `tests/unit/test_graph_rank.py::test_physrag_quality_refuses_a_graph_that_does_not_fit`

### T28: Evidence packets carry hostile or misleading upstream text

- **Boundary:** B5
- **Threat:** `physrag context` (experimental), and the `context` and `lookup_context` tools of `physrag mcp --context`, return, for each exact name asked for, the declaration's docstring and elaborated signature from City's release, and those of declarations its statement names. An agent reads them instead of the source file. Upstream text can hold instructions aimed at the agent; an oversized packet can flood its context; a shortened signature could change what a statement means; a packet could name a revision other than the one it came from.
- **Control:**
  - **Built:**
    - Packets are one JSON document on standard output, with each upstream string in its own field, never mixed into PhysRAG's own text. PhysRAG doesn't act on their content.
    - Each packet has a byte budget, 4,000 by default and 64,000 at most, and at most 20 prerequisites and 20 names a call. Over budget, prerequisites go first, then the docstring is cut at a paragraph and marked as cut. A signature is never shortened, so the legacy single-packet CLI returns an oversized required signature whole, with its size and `budget_exceeded`; the shared MCP tools return `unfit` or an explicit required-metadata error instead.
    - A packet names the commit of the index's corpus it came from. Prerequisites come only from a graph that holds every source of the index at the index's revision, joined by exact name, so they are never from another Mathlib.
    - An index without evidence, or with evidence offsets that don't cover the file in order, is refused; a damaged record is refused, not guessed at.
    - Each evidence file's SHA-256 must match the index's manifest when the MCP context engine opens it, even when ordinary lookup verification is disabled.
    - Over MCP, the tools are offered only with `--context`. Several declarations share one budget: complete signatures first, then docstrings, then prerequisites, each given once. A declaration whose signature can't fit is named in `unfit`, not shortened. The budget covers the entire JSON tool text, including hits, query, provenance and the byte count itself; transport framing is excluded. Tool descriptions say the text is upstream data.
  - **Not built:** `physrag serve` doesn't offer packets.
- **Status:** Partly built
- **Evidence:** `tests/unit/test_context.py::test_a_small_budget_drops_prerequisites_then_doc_but_never_the_signature`, `tests/unit/test_context.py::test_assemble_shares_one_budget_and_never_cuts_a_signature`, `tests/unit/test_mcp_context.py::test_a_changed_evidence_file_is_a_tool_error`, `tests/unit/test_mcp_context.py::test_lookup_context_returns_hits_with_their_evidence_under_one_budget`, `tests/unit/test_context.py::test_requests_out_of_range_and_damaged_evidence_are_refused`, `tests/unit/test_context.py::test_physrag_context_prints_packets_and_names_it_cannot_find`

### T29: Experimental agent accesses answers, unrelated retrieval, or metered inference

- **Boundary:** Local subscription benchmark only; no production interface changes.
- **Threat:** An agent reads benchmark answers or earlier results, uses an unrestricted shell,
  browser or connector, escapes pinned source roots, or falls back to paid API credentials.
- **Control:** The Codex CLI runs a fresh ephemeral thread per task/arm in an empty temporary
  directory with no environment access. The adapter disables built-in execution, browsing,
  connectors, plugins, hooks, memory and skill discovery; only bounded dynamic benchmark tools
  are supplied. The host checks every tool name and schema, and source reads permit only Lean
  files in registered roots, excluding Tau Ceti. Source access is `git grep`/`git show` at frozen
  commits, never upstream builds or scripts. Prompts contain the task only; answers and results
  remain in the host controller. Inherited API keys/endpoint overrides are removed from the CLI
  environment, ChatGPT login is required, and every attempt checks ordinary subscription usage
  is allowed with no funded overflow credits. No credential is copied or passed to a model.
- **Status:** Partly built. Experimental, pending independent human review. This is capability isolation
  through the trusted local CLI and tool broker, not a claim that the CLI itself is sandboxed
  from the host. Model pretraining contamination and shared server prompt caches remain possible.
- **Evidence:** `tests/unit/test_subscription_experiment.py::test_read_boundary`, `tests/unit/test_subscription_experiment.py::test_additive_tools`, `tests/unit/test_subscription_experiment.py::test_no_paid_fallback`, `tests/unit/test_subscription_experiment.py::test_unexpected_tools_fail_closed`, `tests/unit/test_subscription_experiment.py::test_invalid_tool_arguments_return_error`; the saved smoke gate and raw-event audit in
  `experiments/graph-retrieval/results/subscription-agent-v1/` verify the observed runs.

The four-arm follow-up preserves the previous pilot, adds a pre-inference real reranker/evidence gate, and stops with a 30% allowance reserve. Its bounded response wrapper rejects oversized complete responses rather than slicing JSON or signatures. An offline audit in `experiments/final-retrieval/agent_analysis.py` checks each raw session's identities, final usage, tool text and context evidence against the checked index; results are in `experiments/final-retrieval/results/agent/audited-analysis.json`. Experimental free encoders are loaded only through the existing hash-verified CPU ONNX interface, with weights outside Git and no upstream code execution.

The complete context response budget and mandatory MCP evidence verification are checked by
`tests/unit/test_mcp_context.py::test_whole_response_including_unknown_names_and_hits_obeys_budget`,
`tests/unit/test_mcp_context.py::test_mcp_evidence_checksums_are_mandatory_even_without_lookup_verify`
and `tests/unit/test_mcp_context.py::test_mcp_graph_supplies_prerequisites_and_rejects_incompatible_revisions`.

## Keeping this current

A pull request that does any of the following updates this file in the same change, and ticks "Trust or policy" in the pull request template:
- adds a boundary;
- fetches or runs something new;
- adds an output channel;
- changes a control.

A threat moves to **Built** only with a linked test.
