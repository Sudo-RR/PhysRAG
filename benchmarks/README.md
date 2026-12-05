# Benchmarks

Groundwork for D09 ([SPECIFICATION §10](../SPECIFICATION.md#10-benchmark-and-testing-specification)): the selection rules, the formats that record a benchmark, a generator that lists candidate historical tasks, and baseline A.

**Status, 4 December 2026.**
- **The rules are proposed, not frozen.** Nothing drawn under them may be used for evaluation. Freezing them is a maintainer's decision (§9.2); agents may not freeze rules or record exclusions ([AGENTS.md](../AGENTS.md)).
- **No task manifest is committed.** The first one is drawn and committed after the rules are frozen.
- **There are no evaluation queries yet.** [queries/smoke.yaml](queries/smoke.yaml) only checks that the runners work, and is never scored.
- **The external category is short of tasks.** See [Finding: too few external tasks](#finding-too-few-external-tasks).

| Path | What it is |
| --- | --- |
| [rules/v1.yaml](rules/v1.yaml) | Selection rules, version 1 (proposed) |
| [queries/smoke.yaml](queries/smoke.yaml) | Seven smoke queries |
| [rules.schema.json](../src/physrag/benchmark/rules.schema.json), [tasks.schema.json](../src/physrag/benchmark/tasks.schema.json), [queries.schema.json](../src/physrag/benchmark/queries.schema.json) | The formats |
| `physrag benchmark tasks` | Lists candidate tasks from Git history and draws them |
| `physrag benchmark baseline-a` | Runs baseline A on pinned commits |

## Running

```bash
uv run physrag benchmark tasks --out runs/tasks.json
uv run physrag benchmark baseline-a --queries benchmarks/queries/smoke.yaml --out runs/baseline-a.json
```

Both commands use Git only. They read commits, trees and Lean files as data, and never check out, build or run anything from the repositories. They share `.cache/physrag` with `physrag sources resolve`; choose another place with `--cache-dir`.

**Reproducing a run.** Each report records the commit it read from every source. Pass those commits back with `--at`, once per source:

```bash
uv run physrag benchmark tasks --out runs/tasks.json \
  --at physlib=<commit> --at mathlib=<commit> --at tauceti=<commit>
uv run physrag benchmark baseline-a --queries benchmarks/queries/smoke.yaml --out runs/baseline-a.json \
  --at physlib=<commit> --at mathlib=<commit> --at tauceti=<commit> --expect sha256:<digest>
```

The same commits and the same rules give a byte-identical task manifest. Baseline A prints a digest of its inputs and results, and `--expect` fails the run unless it reproduces a digest from an earlier report. The digest leaves out timings and the machine.

**Cost,** measured on one Windows machine on 4 December 2026:

| Command | Cache it fills | First run | Repeat run | Peak memory |
| --- | --- | --- | --- | --- |
| `benchmark tasks` | About 330 MB: history since the day before the first split, and Tau Ceti's tags for its policy | 159 s | 35 s | 130 MiB |
| `benchmark baseline-a`, all three sources | About 230 MB: one full commit of each source | not measured | 66 s | 1.2 GiB |

## Selection rules

[rules/v1.yaml](rules/v1.yaml) fixes how the benchmark is split in time and which changes may become tasks, before any result exists. Every manifest records the SHA-256 of the rules file it was drawn under, so an edit to a frozen file shows up as a mismatch. After freezing, a change means a new file, `v2.yaml`.

### Splits

Changes are split by the UTC date they landed on the tracked branch: the committer date of each first-parent commit. Version 1 uses:

| Split | From | To |
| --- | --- | --- |
| train | 2025-12-01 | 2026-05-31 |
| development | 2026-06-01 | 2026-08-31 |
| test | 2026-09-01 | 2026-11-30 |

Splits may leave gaps but may not overlap. Changes outside every split are not candidates.

### Candidate tasks

Every first-parent commit that landed inside a split, on the tracked ref of a source the rules name, is a candidate task. Its first parent is the frozen pre-change revision. The commit itself is one accepted reference implementation; others may be equally correct (§10.1).

A candidate is excluded for the first of these reasons that applies. The manifest counts each reason per source, which is how §10.1's "report how many candidate tasks this rule excluded" is met.

| Reason | Rule |
| --- | --- |
| `no_parent` | A root commit has no pre-change revision. |
| `automated_author` | The author's name matches `exclude_authors`: bots. |
| `excluded_subject` | The subject starts with `Revert `, `Reapply `, `Merge branch ` or `Merge remote-tracking branch `, ignoring case. These repeat or bundle other changes. |
| `environment_change` | It changes `lean-toolchain`, `lake-manifest.json`, `lakefile.toml` or `lakefile.lean`. The parent's environment is then not the one the change was made in. |
| `no_lean_change` | It adds or modifies no Lean file under the source's registered roots. |
| `too_broad` | It adds, modifies or deletes more than 10 Lean files under the roots. |
| `unaudited_parent` | The source's head is source text only (Tau Ceti), and the parent is not a commit PhysRAG may build. §10.1 forbids building such a task. |
| `reverted` | A later commit in the splits reverts it, naming it by commit or by subject. |
| `repeated` | Its subject, without case, spacing and trailing pull request numbers, repeats an earlier candidate's, in any source. The earliest is kept. This stops a change landed twice from appearing in two splits. |

For a source whose head is source text only, the commits PhysRAG may build come from the source's registry entry: for Tau Ceti, the tags its security policy admits ([tauceti_security.py](../src/physrag/policy/tauceti_security.py)).

### Drawing

Each source counts toward one category: Physlib toward physics, Mathlib toward mathematics, Tau Ceti toward external. In each category and split, the eligible candidates are ordered by SHA-256 of the seed, the source ID and the commit, and the first `draw[split]` are taken: 50 development and 150 test tasks per category, and no training tasks. Training changes stay available as history.

The order does not depend on how many are drawn, so drawing more later only adds tasks to the end of the list.

### Exclusions after the draw

A maintainer may rule out a drawn task, for example one that only renames a lemma. The manifest's `exclusions` list records the task, the reason and the date. It must be recorded before any result is inspected (§10.1). The task stays in the manifest, so the record shows what was excluded.

### Not yet decided

These parts of §10.1 need a decision before the rules are frozen:

- **Freezing each task's dependency graph.** The manifest names each task's parent commit. Resolving the parent's toolchain and locked dependencies, as `physrag sources resolve` does for a head, waits for the builders of Stage 2.
- **Model versions and training cutoffs.** The test split ends on 30 November 2026. A model whose training data reaches past 1 September 2026 may have seen test changes. Which models may be evaluated, and how their cutoffs are recorded, is not yet set.
- **External tasks.** See the finding below.

## Finding: too few external tasks

§10.1 asks for at least 50 Tau Ceti or external reuse tasks. A live run of the generator on 4 December 2026 found 4.

| Source | Commits in the splits | Eligible (train, development, test) | Main exclusions |
| --- | ---: | --- | --- |
| Physlib | 1,031 | 72, 265, 376 | 209 no Lean change, 76 too broad, 33 environment |
| Mathlib | 10,497 | 4,935, 1,852, 1,790 | 858 too broad, 506 no Lean change, 361 bots, 111 environment, 84 repeated |
| Tau Ceti | 52,541 | 0, 0, 4 | **44,983 unaudited parent**, 4,962 bots, 1,706 too broad, 854 no Lean change |

Tau Ceti's policy admitted 9 commits as buildable. §10.1 lets a Tau Ceti task start only from a policy-eligible audited tag, so almost every Tau Ceti change is excluded. That is the rule working as written, not a fault in the generator.

§10.1 allows a second kind of external reuse task: a task in a repository that may be elaborated, such as Physlib, in which external material is relevant reference. Identifying those needs a judgement about each task, which history alone cannot make. The choices are for maintainers:

1. **Define and label external reuse tasks in Physlib** (or another repository that may be elaborated), and record them in the manifest. This stays inside §10.1.
2. **Wait for more audited Tau Ceti tags.** At the current rate this will not reach 50 within the windows above.
3. **A written, human-approved benchmark exception** for unaudited Tau Ceti `main`, naming the sandbox, network and artifact controls, recorded in the manifest. Agents may not grant or widen one (§9.2).

## Task manifest format

`physrag benchmark tasks` writes a JSON document of kind `historical-task-candidates`, checked by [tasks.schema.json](../src/physrag/benchmark/tasks.schema.json) and by cross-field checks when loaded:

- `generator`: the PhysRAG version.
- `rules`: version, status and digest of the rules file.
- `splits`: the splits as drawn.
- `sources`: for each source, its URL, ref, the head commit read, the number of commits in the splits, eligible counts per split, excluded counts per reason, and, for a source-only source, the commits it may build.
- `tasks`: the drawn tasks. Each has an ID (the source and the commit's first 12 digits), its source, category, split and rank, the commit, its parent, the time it landed, the pull request number if the subject names one, the subject, the roots it touches, and how many Lean files it added, modified and deleted.
- `exclusions`: tasks ruled out after the draw.

Subjects come from upstream. Every unprintable character in them, such as an escape sequence or a bidirectional control, is replaced by a space, and they are cut to 200 characters. A loaded manifest is refused if a task repeats an ID, names a source, category or split the manifest lacks, landed outside its split, or breaks the rank sequence.

## Queries

[queries.schema.json](../src/physrag/benchmark/queries.schema.json) defines a query set. A smoke set has no split and no labels. An evaluation set belongs to one split, and each of its queries has strata, says whether an answer exists, and, if one does, carries labels graded 1 (related) to 3 (exactly right). Each query records the origin of its text.

How evaluation queries are written, labelled and pooled is set by §10.1 and is not built yet. In outline:

- **Independent text.** Natural-language queries come from text written independently of what is indexed: pull request and issue descriptions, API-map prose, community questions, task statements. A query paraphrased from an indexed docstring or signature goes into its own stratum, `docstring_paraphrase`, and does not count toward Q05.
- **Pooled judging.** For each test query, judges label the union of every system's top 20 results, plus labels found independently, after the systems are frozen. Unjudged results count as not relevant.
- **Leakage.** Query sets follow the same splits as tasks, and near duplicates across splits are removed. Checking queries for near duplicates is not built yet.

## Baseline A

Baseline A is "grep plus file reads" from §10.2, made deterministic so that a run can be repeated exactly:

1. **Terms.** The query is case-folded and split into words and single non-ASCII symbols such as `ℝ`. Common English words and single ASCII letters are dropped. At most 16 terms are kept.
2. **Grep.** Every Lean file under the source's registered roots, at a pinned commit, is searched for each term as a fixed string, ignoring case.
3. **Read.** Each file with a match is divided into declarations, each running from its doc comment or header to the next declaration. Names are qualified with their `namespace`.
4. **Rank.** Declarations are ordered by the number of distinct terms they contain, then terms in their name, then matches, then source, path and line. The first `k` (default 20) are the result.

Files are read from Git objects in a full clone of the one pinned commit, never checked out. Links, submodules, files over 4 MiB and paths with unprintable characters are skipped, and the report lists each one. A source with more than 1 GiB of Lean files under its roots is refused.

Not yet included:
- **Local Lean lookup,** the rest of baseline A in §10.2. It needs a built environment, so it waits for the isolated builders of Stage 2.
- **Elaborated names.** Nothing is elaborated, so declarations made by macros or `variable` binders are invisible.

**Size.** Baseline A holds one source in memory at a time. On 4 December 2026 the sources held:

| Source | Lean files | Bytes | Declarations |
| --- | ---: | ---: | ---: |
| Physlib | 1,707 | 19.7 MB | 29,142 |
| Mathlib | 8,754 | 101 MB | 263,098 |
| Tau Ceti | 57,664 | 739 MB | 785,504 |

Tau Ceti sets the memory peak, and it grows quickly. When it passes the 1 GiB limit, baseline A refuses it, and the limit, or how a source is loaded, needs revisiting.
