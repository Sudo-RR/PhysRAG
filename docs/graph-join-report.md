# City graph join and coverage report

How Physlib City's frozen declaration graphs fit PhysRAG's frozen evaluation index, measured on 10 December 2026. It is Phase I of the maintainer's brief of that day, "Mathematical Knowledge Graph Integration and Retrieval Research". [docs/graph.md](graph.md) describes the graph; [the research report](graph-retrieval-report.md) says what it was used for.

## What was joined

**The index:** the frozen evaluation index of [benchmarks/lookup-evaluation-v1.yaml](../benchmarks/lookup-evaluation-v1.yaml).
- Digest `sha256:779ff9e4ce93e7b69ac60d815927a16c05bc1404916b8398179eefb6df6195c8`, recomputed from its files, and all five files match their checksums.
- 278,391 rows: Mathlib at `e97ceade1435` and Physlib's repository at `22985cd1281c`, embedded with BAAI/bge-small-en-v1.5.

**The graph:** City's release `city-frozen-v1-me97ceade1435e4c0bcdcc604f771a524fa375b94-p22985cd1281c320ebf6a3dc30a2032c5b55ae83d`.
- The maintainer approved its download in chat. All 9 files pass `sha256sum -c SHA256SUMS`.
- The two archives were listed before extraction: 556 and 115 files, none with a path that leaves the directory. They were extracted as data only.
- The reader in both archives is byte-identical to the one reviewed at City commit `96f955ea012f` (SHA-256 `8dd3e8d3…`).
- City's bundle says the snapshots are **independent**: Physlib `22985cd1281c` was built against Mathlib `fc4f59e577fe`, not the indexed Mathlib `e97ceade1435`.

| Library | Revision | Toolchain | Kernel declarations | References |
| --- | --- | --- | ---: | ---: |
| Mathlib | `e97ceade1435` | v4.37.0-rc2 | 602,424 | 26,505,211 |
| Physlib | `22985cd1281c` | v4.36.0 | 62,484 | 5,195,882 |

**The PhysRAG graph** built from it by `physrag graph build`:
- **Digest:** `sha256:6135e584a43d510cf73f2f25396e493db943d4e7ffc03fad771be6651203ea7b`.
- **Nodes:** 695,723, in five environments:
  - Mathlib `e97ceade1435`: 602,424;
  - Physlib `22985cd1281c`: 61,743;
  - Mathlib `fc4f59e577fe`, as Physlib's dependency: 17,640, referred to and never declared;
  - two "unknown" environments, one per library: Lean core, Batteries and other packages City couldn't name.
- **Edges:** 21,612,882, merged from 31,621,735 references. One edge stands for every kind of reference between the same two nodes.
- **Exclusions:** the registry excludes Physlib Alpha's `TauCeti` folder, so 741 Physlib declarations and 79,358 references to or from them are left out.

## Declaration join

City's own checker, `tools/check_physrag_join.py`, was run against the index, and `physrag graph check --index` joined it independently. Both join by exact (source, name), and both match **273,151 of 278,391 rows (98.1%)**.

| | Mathlib | Physlib |
| --- | ---: | ---: |
| Rows joined | 246,003 | 27,148 |
| Rows not joined | 4,541 | 699 |
| Distinct names not joined | 4,523 | 696 |

The rows that don't join, classified by name and file. The classes are diagnostics, and nothing joins on them:

| Class | Mathlib | Physlib |
| --- | ---: | ---: |
| Private in City: the name exists only under `_private.` | 3,439 | 693 |
| City's name has a namespace the row lacks, in the same file | 484 | 0 |
| Same last component in the same file, different prefix | 500 | 0 |
| No City declaration with that last component | 84 | 3 |
| A `$typeName` template the extractor didn't expand | 14 | 0 |
| An instance whose name City doesn't hold | 2 | 0 |

**Private declarations.** The index extracts `private` declarations under their written names. City records them under Lean's mangled `_private.<module>.<n>.<name>` names, which the brief's rules forbid demangling into a join. They are the large majority of misses.

**Namespace and prefix differences.** The index's name and City's kernel name have the same last component in the same file, but different prefixes. Examples: `Basis.eq_bot_of_rank_eq_zero` in `Mathlib/LinearAlgebra/Basis/Submodule.lean`, whose City name has a namespace the row lacks, and `AddMonoid.MulEquiv.coprodCongr` in `Mathlib/GroupTheory/Coprod/Basic.lean`, whose prefix differs.

**Other findings:**
- **Duplicate identifiers:** 17 (source, name) groups, 39 rows in all, share a name in the index. Each joins the same node.
- **Source paths:** one joined row's file differs from City's: `CategoryTheory.forget`.

## City's declarations against the index

| | Mathlib | Physlib |
| --- | ---: | ---: |
| Declarations kept | 602,424 | 61,743 |
| Private | 92,330, none indexed | 11,059, none indexed |
| Generated (no exact source range, or an internal name) | 263,619, 12 indexed | 30,478, 2 indexed |
| Neither | 333,728 | 30,518 |
| … of which indexed | 245,990 | 27,146 |
| … not indexed | 87,738 | 3,372 |

**Neither private nor generated, yet not indexed:** 87,738 Mathlib declarations (65,256 theorems, 17,512 definitions, 4,744 constructors). A random sample of 15 shows declarations that Lean or an attribute makes, rather than ones the source writes out. Each example below was checked against Mathlib's source at `e97ceade1435`:
- `@[to_additive]` twins: `le_of_forall_pos_sub_le`, from `le_of_forall_one_lt_div_le` in `Mathlib/Algebra/Order/Group/DenselyOrdered.lean`; `Finset.zsmul_eq_empty`, from `zpow_eq_empty`;
- `@[simps]` lemmas: `Subgroup.centerToMulOpposite_apply_coe`;
- instances named by Lean: `instAddCommMonoidEReal`, from the `deriving` clause of `EReal` in `Mathlib/Data/EReal/Basic.lean`;
- constructors: 4,744 in all.

For 65,880 of them, the name minus its last component is an indexed declaration. These are user-facing in Lean but invisible to the lookup today. The brief says not to embed them at this stage, so they are only intermediate graph nodes.

## Edge coverage

Every reference kind and direction was counted against the index. An end is **indexed** when its node joins an index row. Counts are merged edges with that kind bit; one edge may carry several bits.

| Kind | From → to | Edges | From an indexed row | Both ends indexed | Indexed → private or generated |
| --- | --- | ---: | ---: | ---: | ---: |
| Type | Mathlib → Mathlib | 7,948,300 | 3,587,558 | 1,759,718 | 9,510 |
| Type | Mathlib → unknown | 2,104,936 | 821,917 | 0 | 0 |
| Type | Physlib → Physlib | 265,478 | 157,838 | 110,624 | 4,454 |
| Type | Physlib → its Mathlib `fc4f59e` | 1,153,694 | 679,280 | 0 | 0 |
| Type | Physlib → unknown | 370,882 | 171,684 | 0 | 0 |
| Proof | Mathlib → Mathlib | 10,099,647 | 5,789,439 | 2,722,613 | 145,097 |
| Proof | Mathlib → unknown | 4,099,231 | 2,139,220 | 0 | 0 |
| Proof | Physlib → Physlib | 313,646 | 227,773 | 150,231 | 23,726 |
| Proof | Physlib → its Mathlib `fc4f59e` | 1,905,283 | 1,363,651 | 0 | 0 |
| Proof | Physlib → unknown | 759,680 | 430,257 | 0 | 0 |
| Value | Mathlib → Mathlib | 1,383,786 | 732,263 | 337,996 | 75,118 |
| Value | Mathlib → unknown | 869,311 | 174,653 | 0 | 0 |
| Value | Physlib → Physlib | 67,794 | 44,415 | 22,400 | 11,401 |
| Value | Physlib → its Mathlib `fc4f59e` | 180,767 | 122,195 | 0 | 0 |
| Value | Physlib → unknown | 99,300 | 37,049 | 0 | 0 |

**Statements are well connected:**
- Indexed Mathlib rows have a median of 6 type edges to other indexed rows, and a 95th percentile of 18. 5,465 of 246,002 have none.
- Indexed Physlib rows have a median of 3; 2,829 of 27,148 have none.

**No verified edge joins Physlib to the indexed Mathlib.** Every Physlib reference into Mathlib leads to the Mathlib Physlib was built against, `fc4f59e577fe`. Of its 17,640 nodes, 17,611 have a declaration of the same exact name in the indexed Mathlib. That name map is the only bridge, and the experiments use it only as a labelled heuristic.

## Effects of the exclusion policy

The registry's exclusion of Physlib Alpha's `TauCeti` folder is applied when the graph is built:
- 741 declarations and 79,358 references are left out;
- no edge leads into or out of the folder, so no walk passes through it;
- no Tau Ceti row is in the index, so none could be joined.

The name map lost 420 nodes it had held in a prototype built without the exclusion, from 18,031 to 17,611. The prototype's experiment results were otherwise the same.

## Unresolved compatibility issues

- **Two Mathlibs.** Physlib's dependency edges point at Mathlib `fc4f59e577fe`; the index holds `e97ceade1435`. City's release has no graph of `fc4f59e577fe` itself, so nothing can check that a same-name declaration means the same thing in both. Fixing that needs one of:
  - an index and a graph of Mathlib at Physlib's pinned revision;
  - a City bundle whose Mathlib is the one Physlib was built against.
- **Private names.** 4,132 index rows (3,439 Mathlib and 693 Physlib) can join only by demangling `_private.` names. The brief forbids that, and it is left undone.
- **Names the index never sees.** 87,738 Mathlib declarations, from `to_additive`, `simps`, instances and fields, are graph nodes without index rows.

## Reproducing

```bash
uv run physrag graph build --bundle <release>/bundle.json --out graph
uv run physrag graph check --graph graph --index <index store> --json
```

City's own check, from a checkout of City at the release's commit:

```bash
python -I tools/check_physrag_join.py --bundle <release>/bundle.json --index <index store>
```

The class table comes from [experiments/graph-retrieval/join_classes.py](../experiments/graph-retrieval/join_classes.py), and the edge table from [edge_coverage.py](../experiments/graph-retrieval/edge_coverage.py).
