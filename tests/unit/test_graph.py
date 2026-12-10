"""The declaration graph: imported from a City bundle with City's reviewed reader, saved and
checked, walked within bounds, and joined to index rows by exact name only."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from physrag.api.cli import build_parser, graph_command
from physrag.dense.index import DenseIndex
from physrag.graph import city as city_module
from physrag.graph.city import CityError, load_reader, open_bundle
from physrag.graph.join import check_revisions, declared_coverage, join_rows
from physrag.graph.store import (
    ALL,
    DOCSTRING,
    GENERATED,
    OUTSIDE_ROOTS,
    OWNED,
    PRIVATE,
    PROOF,
    TYPE,
    VALUE,
    Graph,
    GraphError,
    build_graph,
    load_graph,
    neighbours,
    same_name_map,
    walk,
)
from support.city import (
    DEPENDENCY_REV,
    EXCLUDES,
    MATHLIB_REV,
    PHYSLIB_REV,
    ROOTS,
    Library,
    declaration,
    sample_libraries,
    write_bundle,
)
from support.lookup import World, make_world


@pytest.fixture
def bundle_path(tmp_path: Path) -> Path:
    return write_bundle(tmp_path / "bundle", *sample_libraries())


@pytest.fixture
def built(bundle_path: Path, tmp_path: Path) -> Path:
    """A saved graph not yet opened: Windows will not change a file while it is mapped."""
    build_graph(open_bundle(bundle_path), tmp_path / "graph", roots=ROOTS, excludes=EXCLUDES)
    return tmp_path / "graph"


@pytest.fixture
def graph(built: Path) -> Graph:
    return load_graph(built)


def node(graph: Graph, source: str, name: str) -> int:
    return graph.node_index()[(graph.library_environment(source), name)]


def names(graph: Graph, nodes: np.ndarray) -> list[str]:
    return sorted(graph.names[int(n)] for n in nodes)


def test_the_bundle_is_read_with_the_reviewed_reader(bundle_path: Path) -> None:
    bundle = open_bundle(bundle_path)
    assert [library.source for library in bundle.libraries] == ["mathlib", "physlib"]
    assert bundle.mode == "independent"
    physlib = bundle.libraries[1]
    assert physlib.revision == PHYSLIB_REV
    assert physlib.dependency_mathlib is not None
    assert physlib.dependency_mathlib["revision"] == DEPENDENCY_REV


def test_an_unreviewed_reader_is_never_run(bundle_path: Path) -> None:
    for reader in bundle_path.parent.glob("*/sdk/physrag_artifacts.py"):
        reader.write_text("raise SystemExit('ran')\n", encoding="utf-8")
    with pytest.raises(CityError, match="was not reviewed"):
        open_bundle(bundle_path)


def test_every_library_must_carry_the_same_reader(bundle_path: Path) -> None:
    first = sorted(bundle_path.parent.glob("*/sdk/physrag_artifacts.py"))[0]
    first.write_bytes(first.read_bytes() + b"\n")
    with pytest.raises(CityError, match="different readers"):
        open_bundle(bundle_path)


def test_a_missing_or_oversized_reader_is_refused(tmp_path: Path) -> None:
    with pytest.raises(CityError, match="missing"):
        load_reader(tmp_path / "absent.py")
    big = tmp_path / "big.py"
    big.write_bytes(b"#" * (city_module.MAX_READER_BYTES + 1))
    with pytest.raises(CityError, match="larger"):
        load_reader(big)


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ("not json", "not JSON"),
        ("[]", "no libraries"),
        ('{"libraries": {}}', "1 to 16 libraries"),
        ('{"libraries": {"m": 1}}', "not an object"),
        ('{"libraries": {"m": {"manifest": "../x.json"}}}', "outside its directory"),
        ('{"libraries": {"m": {"manifest": "a\\\\b.json"}}}', "invalid path"),
    ],
)
def test_malformed_bundles_are_refused(tmp_path: Path, document: str, message: str) -> None:
    path = tmp_path / "bundle.json"
    path.write_text(document, encoding="utf-8")
    with pytest.raises(CityError, match=message):
        open_bundle(path)


def test_city_reader_errors_become_city_errors(bundle_path: Path) -> None:
    document = json.loads(bundle_path.read_text(encoding="utf-8"))
    document["libraries"]["mathlib"]["sha256"] = "0" * 64
    bundle_path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CityError, match="rejected the bundle"):
        open_bundle(bundle_path)
    with pytest.raises(CityError, match="no bundle"):
        open_bundle(bundle_path.parent / "absent.json")


def test_nodes_keep_their_environment_and_metadata(graph: Graph) -> None:
    flags = graph.arrays["node_flags"]
    group = node(graph, "mathlib", "Group")
    assert flags[group] & OWNED
    assert flags[group] & DOCSTRING
    assert graph.kinds[graph.arrays["node_kind"][group]] == "inductive"
    assert graph.modules[graph.arrays["node_module"][group]] == "Mathlib.Algebra.Group"
    assert graph.module_paths[graph.arrays["node_module"][group]] == "Mathlib/Algebra/Group.lean"
    assert graph.arrays["node_line"][group] == 3
    aux = node(graph, "mathlib", "_private.Mathlib.Algebra.Ring.0.Ring.aux")
    assert flags[aux] & PRIVATE
    assert flags[aux] & GENERATED
    assert graph.arrays["node_line"][aux] == -1
    tool = node(graph, "physlib", "Tool.run")
    assert flags[tool] & OUTSIDE_ROOTS
    assert not flags[node(graph, "physlib", "Mechanics.energy")] & OUTSIDE_ROOTS
    assert (
        graph.namespaces[graph.arrays["node_namespace"][node(graph, "mathlib", "Ring.add_comm")]]
        == "Ring"
    )


def test_reference_kinds_merge_on_one_edge(graph: Graph) -> None:
    mul_one, group = node(graph, "mathlib", "Group.mul_one"), node(graph, "mathlib", "Group")
    a = graph.arrays
    start, end = a["out_indptr"][mul_one], a["out_indptr"][mul_one + 1]
    edges = dict(
        zip(a["out_indices"][start:end].tolist(), a["out_kinds"][start:end].tolist(), strict=True)
    )
    assert edges[group] == TYPE | PROOF
    assert names(graph, neighbours(graph, [group], kinds=ALL, direction="in")) == [
        "Group.mul_one",
        "Group.one_mul",
        "Ring",
    ]
    assert names(graph, neighbours(graph, [group], kinds=VALUE, direction="in")) == ["Ring"]
    assert len(neighbours(graph, [], kinds=ALL, direction="out")) == 0
    assert len(neighbours(graph, [group], kinds=ALL, direction="out")) == 0
    with pytest.raises(ValueError, match="direction"):
        neighbours(graph, [group], kinds=ALL, direction="up")


def test_excluded_modules_leave_no_trace(graph: Graph) -> None:
    assert "TauCeti.thing" not in graph.names
    physlib = graph.manifest["libraries"]["physlib"]
    assert physlib["excludedDeclarations"] == 1
    assert physlib["excludedReferences"] == 2
    energy = node(graph, "physlib", "Mechanics.energy")
    assert names(graph, neighbours(graph, [energy], kinds=ALL, direction="in")) == [
        "Mechanics.energy_nonneg"
    ]


def test_references_into_another_mathlib_stay_apart(graph: Graph) -> None:
    energy = node(graph, "physlib", "Mechanics.energy")
    targets = neighbours(graph, [energy], kinds=ALL, direction="out")
    envs = [graph.environments[int(graph.arrays["node_env"][t])] for t in targets]
    assert {(env["role"], env["revision"]) for env in envs} == {("dependency", DEPENDENCY_REV)}
    assert node(graph, "mathlib", "Ring") not in targets.tolist()
    # The same-name map is a heuristic the caller asks for; a name absent from the bundle's
    # Mathlib maps to nothing.
    mapped = same_name_map(graph, source="physlib", into="mathlib")
    by_name = {graph.names[k]: graph.names[v] for k, v in mapped.items()}
    assert by_name == {"Ring": "Ring"}
    unknown = [env for env in graph.environments if env["role"] == "unknown"]
    assert unknown == [
        {
            "source": None,
            "revision": None,
            "environmentId": None,
            "role": "unknown",
            "referencedBy": "mathlib",
        }
    ]


def test_module_imports_are_kept_apart_from_references(graph: Graph) -> None:
    a = graph.arrays
    ring = graph.modules.index("Mathlib.Algebra.Ring")
    imported = a["import_indices"][a["import_indptr"][ring] : a["import_indptr"][ring + 1]]
    assert sorted(graph.modules[i] for i in imported) == ["Init.Core", "Mathlib.Algebra.Group"]
    assert graph.manifest["counts"]["moduleImports"] == 2


def test_walks_are_bounded_and_deterministic(graph: Graph) -> None:
    add_comm = node(graph, "mathlib", "Ring.add_comm")
    full = walk(graph, [add_comm], [(ALL, "out")], depth=3, max_nodes=100)
    assert not full.truncated
    got = dict(zip(names(graph, full.nodes), [0] * len(full.nodes), strict=True))
    assert set(got) >= {
        "Ring",
        "Group",
        "Group.one_mul",
        "_private.Mathlib.Algebra.Ring.0.Ring.aux",
    }
    depth = {graph.names[int(n)]: int(d) for n, d in zip(full.nodes, full.depth, strict=True)}
    assert (depth["Ring.add_comm"], depth["Ring"], depth["Group"]) == (0, 1, 2)
    small = walk(graph, [add_comm], [(ALL, "out")], depth=3, max_nodes=2)
    assert small.truncated
    assert len(small.nodes) == 2
    assert walk(graph, [add_comm], [(ALL, "out")], depth=3, max_nodes=2).nodes.tolist() == (
        small.nodes.tolist()
    )
    # Only indexed-like nodes are passed through: the private helper is reached, not crossed.
    through = (graph.arrays["node_flags"] & PRIVATE) == 0
    held = walk(graph, [add_comm], [(PROOF, "out")], depth=2, max_nodes=100, through=through)
    assert "Group.one_mul" not in names(graph, held.nodes)
    hub = walk(
        graph, [node(graph, "mathlib", "Group")], [(ALL, "in")], depth=1, max_nodes=10, max_degree=2
    )
    assert names(graph, hub.nodes) == ["Group"]
    with pytest.raises(ValueError, match="depth"):
        walk(graph, [add_comm], [(ALL, "out")], depth=-1, max_nodes=1)


def test_a_saved_graph_is_checked_before_use(built: Path) -> None:
    path = built
    (path / "out_kinds.npy").write_bytes((path / "out_kinds.npy").read_bytes() + b"\0")
    with pytest.raises(GraphError, match=r"out_kinds\.npy does not match"):
        load_graph(path)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    manifest["counts"]["nodes"] += 1
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(GraphError, match="digest"):
        load_graph(path)
    with pytest.raises(GraphError, match="node count"):
        load_graph(path, verify=False)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda m: m.update(kind="other"), "not a version 1"),
        (lambda m: m["files"].pop("names.txt"), "does not list"),
    ],
)
def test_manifests_of_other_kinds_are_refused(
    built: Path, change: Callable[[dict[str, Any]], object], message: str
) -> None:
    manifest = json.loads((built / "manifest.json").read_text(encoding="utf-8"))
    change(manifest)
    (built / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(GraphError, match=message):
        load_graph(built)


def test_inconsistent_arrays_are_refused(built: Path) -> None:
    np.save(
        built / "out_indices.npy",
        np.full(len(np.load(built / "out_indices.npy")), 99999, dtype=np.int32),
    )
    with pytest.raises(GraphError, match="outside the graph"):
        load_graph(built, verify=False)


def test_a_graph_is_never_written_over(bundle_path: Path, tmp_path: Path) -> None:
    (tmp_path / "taken").mkdir()
    with pytest.raises(GraphError, match="already exists"):
        build_graph(open_bundle(bundle_path), tmp_path / "taken", roots=ROOTS, excludes=EXCLUDES)
    with pytest.raises(GraphError, match="no graph"):
        load_graph(tmp_path / "taken")


def test_malformed_declarations_are_refused(tmp_path: Path) -> None:
    mathlib, physlib = sample_libraries()
    mathlib.add("Mathlib.Bad", declaration("Bad\nname", "Mathlib.Bad"))
    path = write_bundle(tmp_path / "bundle", mathlib, physlib)
    with pytest.raises(GraphError, match="invalid declaration name"):
        build_graph(open_bundle(path), tmp_path / "graph", roots=ROOTS, excludes=EXCLUDES)


def test_shard_errors_found_by_the_reader_are_refused(bundle_path: Path, tmp_path: Path) -> None:
    shard = sorted(bundle_path.parent.glob("mathlib-*/declarations.json.shards/*.json"))[0]
    shard.write_bytes(shard.read_bytes().replace(b'"Group', b'"Grwup', 1))
    with pytest.raises(GraphError, match="SHA-256 mismatch"):
        build_graph(open_bundle(bundle_path), tmp_path / "graph", roots=ROOTS, excludes=EXCLUDES)


def sample_rows() -> list[list[object]]:
    return [
        ["mathlib", "Mathlib/Algebra/Group.lean", 3, "inductive", "Group"],
        ["mathlib", "Mathlib/Algebra/Group.lean", 4, "theorem", "Group.mul_one"],
        ["mathlib", "Mathlib/Somewhere/Else.lean", 9, "theorem", "Group.mul_one"],
        ["mathlib", "Mathlib/Algebra/Ring.lean", 5, "lemma", "Ring.aux"],
        ["physlib", "Physlib/Mechanics.lean", 2, "def", "Mechanics.energy"],
    ]


def test_rows_join_nodes_by_exact_name_only(graph: Graph) -> None:
    join = join_rows(graph, sample_rows())
    assert join.joined == {"mathlib": 3, "physlib": 1}
    assert join.missing == {"mathlib": 1}  # never by stripping _private
    assert join.duplicates == 2
    assert join.path_mismatches == 1
    assert join.row_node[3] == -1
    coverage = declared_coverage(graph, join)
    assert (coverage["mathlib"]["private"], coverage["mathlib"]["privateJoined"]) == (1, 0)
    assert coverage["mathlib"]["neitherJoined"] == 2
    assert coverage["physlib"]["declarations"] == 3


def test_joins_need_the_same_revisions(graph: Graph) -> None:
    check_revisions(graph, [{"source": "mathlib", "commit": MATHLIB_REV}])
    with pytest.raises(GraphError, match="cannot be joined"):
        check_revisions(graph, [{"source": "mathlib", "commit": "d" * 40}])
    with pytest.raises(GraphError, match="no library"):
        check_revisions(graph, [{"source": "other", "commit": MATHLIB_REV}])
    with pytest.raises(GraphError, match="no library"):
        graph.library_environment("other")


def test_a_bundle_with_one_library_builds(tmp_path: Path) -> None:
    lone = Library("example", "e" * 40, "https://example.invalid/example")
    lone.add("Example.Basic", declaration("Example.one", "Example.Basic"))
    path = write_bundle(tmp_path / "bundle", lone)
    report = build_graph(open_bundle(path), tmp_path / "graph", roots={}, excludes={})
    assert report.libraries["example"]["declarations"] == 1
    loaded = load_graph(tmp_path / "graph")
    assert loaded.manifest["counts"]["edges"] == 0
    assert loaded.bytes_on_disk() > 0


def world_bundle(world: World, root: Path) -> Path:
    """A City bundle of the world's two sources, at the index's revisions, whose declarations
    are the index's rows but one, plus a private helper."""
    index = DenseIndex(world.index)
    commits = {str(c["source"]): str(c["commit"]) for c in index.manifest["corpus"]}
    libraries = {
        source: Library(source, commit, f"https://example.invalid/{source}")
        for source, commit in commits.items()
    }
    for source, path, _line, _kind, name in index.rows[1:]:
        module = str(path).removesuffix(".lean").replace("/", ".")
        libraries[str(source)].add(module, declaration(str(name), module))
    first = next(iter(libraries.values()))
    first.add("Example.Hidden", declaration("_private.X.0.y", "Example.Hidden", private=True))
    return write_bundle(root, *libraries.values())


def test_the_graph_commands_build_check_and_join(tmp_path: Path) -> None:
    world = make_world(tmp_path / "world")
    bundle = world_bundle(world, tmp_path / "bundle")
    out = io.StringIO()
    graph_dir = tmp_path / "graph"
    argv = ["graph", "build", "--bundle", str(bundle), "--out", str(graph_dir)]
    args = build_parser().parse_args([*argv, "--config", str(world.config)])
    assert graph_command(args, out) == 0, out.getvalue()
    assert "references kept" in out.getvalue()
    out = io.StringIO()
    args = build_parser().parse_args(
        ["graph", "check", "--graph", str(graph_dir), "--index", str(world.index)]
    )
    assert graph_command(args, out) == 0, out.getvalue()
    text = out.getvalue()
    assert "rows join a node by exact name" in text
    assert ", 1 do not" in text
    out = io.StringIO()
    args = build_parser().parse_args(["graph", "check", "--graph", str(graph_dir), "--json"])
    assert graph_command(args, out) == 0
    assert "join" not in json.loads(out.getvalue())


def test_the_graph_commands_report_errors(tmp_path: Path) -> None:
    world = make_world(tmp_path / "world")
    bundle = world_bundle(world, tmp_path / "bundle")
    bad = tmp_path / "bad.yaml"
    bad.write_text("schema_version: 9\n", encoding="utf-8")
    out = io.StringIO()
    args = build_parser().parse_args(
        [
            "graph",
            "build",
            "--bundle",
            str(bundle),
            "--out",
            str(tmp_path / "g"),
            "--config",
            str(bad),
        ]
    )
    assert graph_command(args, out) == 1
    assert "invalid" in out.getvalue()
    out = io.StringIO()
    other = tmp_path / "other.yaml"
    other.write_text(
        world.config.read_text(encoding="utf-8").replace("id: second", "id: third"),
        encoding="utf-8",
    )
    args = build_parser().parse_args(
        [
            "graph",
            "build",
            "--bundle",
            str(bundle),
            "--out",
            str(tmp_path / "g"),
            "--config",
            str(other),
        ]
    )
    assert graph_command(args, out) == 1
    assert "not in the registry: second" in out.getvalue()
    out = io.StringIO()
    args = build_parser().parse_args(["graph", "check", "--graph", str(tmp_path / "none")])
    assert graph_command(args, out) == 1
    assert "no graph" in out.getvalue()


def test_a_graph_of_other_revisions_is_not_joined(tmp_path: Path) -> None:
    world = make_world(tmp_path / "world")
    lone = Library("example", "e" * 40, "https://example.invalid/example")
    lone.add("Example.Basic", declaration("Example.one", "Example.Basic"))
    build_graph(
        open_bundle(write_bundle(tmp_path / "bundle", lone)), tmp_path / "g", roots={}, excludes={}
    )
    out = io.StringIO()
    args = build_parser().parse_args(
        ["graph", "check", "--graph", str(tmp_path / "g"), "--index", str(world.index)]
    )
    assert graph_command(args, out) == 1
    assert "cannot be joined" in out.getvalue()
