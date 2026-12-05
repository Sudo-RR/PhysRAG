"""The ``physrag benchmark`` commands, run against local repositories."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from physrag.api.cli import benchmark_baseline_a, benchmark_tasks, main
from physrag.benchmark.tasks import load_task_manifest
from physrag.registry.urls import comparable_url
from support.benchmark import registry_document, rules_document, source_entry
from support.git_remote import LocalRemote

EXAMPLE_URL = "https://github.com/example/Example.git"
EXTERNAL_URL = "https://github.com/example/External.git"
SPARE_URL = "https://github.com/example/Spare.git"
LEAN = "/-- The Poisson bracket. -/\ntheorem poisson : True := trivial\n"


class Bench:
    """Three registered sources: ``example`` (approved), ``external`` (source text only,
    built from its main branch) and ``spare`` (disabled)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.example = LocalRemote(root / "example")
        self.example.commit(
            {"Example.lean": "-- root\n", "Example/A.lean": LEAN},
            "initial",
            date="2025-12-20T00:00:00Z",
        )
        self.example.commit({"Example/B.lean": LEAN}, "feat: b", date="2026-02-05T00:00:00Z")
        self.example_head = self.example.commit(
            {"Example/C.lean": LEAN}, "feat: c", date="2026-03-05T00:00:00Z"
        )
        self.external = LocalRemote(root / "external")
        self.external.commit({"External/A.lean": LEAN}, "initial", date="2026-01-05T00:00:00Z")
        self.external_head = self.external.commit(
            {"External/B.lean": LEAN}, "feat: x", date="2026-03-10T00:00:00Z"
        )
        self.config = self.write("sources.yaml", self.registry())
        self.rules = self.write("rules.yaml", self.rules_document())
        self.queries = self.write("queries.yaml", self.query_document())

    def registry(self) -> dict[str, Any]:
        return registry_document(
            source_entry("example", EXAMPLE_URL, "Example"),
            source_entry(
                "external",
                EXTERNAL_URL,
                "External",
                trust={"source": "external", "head": "source_only", "execution": "isolated"},
                elaboration_ref={"ref": "refs/heads/main"},
            ),
            source_entry("spare", SPARE_URL, "Spare", enabled=False),
        )

    @staticmethod
    def rules_document() -> dict[str, Any]:
        document = rules_document()
        document["tasks"]["categories"] = {"example": "physics", "external": "external"}
        return document

    @staticmethod
    def query_document() -> dict[str, Any]:
        return {
            "schema_version": 1,
            "id": "cli",
            "purpose": "smoke",
            "queries": [
                {"id": "q1", "text": "Poisson bracket", "origin": "unit test"},
                {"id": "q2", "text": "poisson", "origin": "unit test", "sources": ["example"]},
            ],
        }

    def write(self, name: str, document: dict[str, Any]) -> Path:
        path = self.root / "inputs" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml.safe_dump(document), encoding="utf-8")
        return path

    @property
    def url_map(self) -> dict[str, str]:
        return {
            comparable_url(EXAMPLE_URL): self.example.url,
            comparable_url(EXTERNAL_URL): self.external.url,
        }

    def tasks(self, out_path: Path, **kwargs: Any) -> tuple[int, str]:
        kwargs.setdefault("cache_dir", self.root / "cache")
        kwargs.setdefault("at", [])
        out = io.StringIO()
        code = benchmark_tasks(
            kwargs.pop("config", self.config),
            kwargs.pop("rules", self.rules),
            out_path,
            out=out,
            protocols=("file",),
            url_map=self.url_map,
            policies={},
            **kwargs,
        )
        return code, out.getvalue()

    def baseline(self, out_path: Path, **kwargs: Any) -> tuple[int, str]:
        kwargs.setdefault("cache_dir", self.root / "cache")
        kwargs.setdefault("at", [])
        kwargs.setdefault("only", None)
        kwargs.setdefault("k", 20)
        kwargs.setdefault("expect", None)
        out = io.StringIO()
        code = benchmark_baseline_a(
            kwargs.pop("config", self.config),
            kwargs.pop("queries", self.queries),
            out_path,
            out=out,
            protocols=("file",),
            url_map=self.url_map,
            **kwargs,
        )
        return code, out.getvalue()


@pytest.fixture(scope="module")
def bench(tmp_path_factory: pytest.TempPathFactory) -> Bench:
    return Bench(tmp_path_factory.mktemp("bench"))


# --- benchmark tasks ---------------------------------------------------------------------


def test_tasks_are_listed_drawn_and_written(bench: Bench, tmp_path: Path) -> None:
    out_path = tmp_path / "out" / "tasks.json"
    code, output = bench.tasks(out_path)
    assert code == 0, output
    lines = output.splitlines()
    assert (
        lines[0] == f"example (physics): 2 commit(s) in the splits, head {bench.example_head[:12]}"
    )
    assert lines[1] == "  eligible   train 0, development 1, test 1"
    assert lines[2] == "  excluded   none"
    assert lines[4] == "  eligible   train 0, development 0, test 0"
    assert lines[5] == "  excluded   no_parent 1, unaudited_parent 1"
    assert lines[6] == "  buildable  1 commit(s) may be built"
    assert lines[-1] == (
        f"Wrote 2 task(s) to {out_path.as_posix()} (rules v1, proposed: a draft, not for "
        "evaluation)."
    )
    manifest = load_task_manifest(out_path)
    assert [task.split for task in manifest.tasks] == ["development", "test"]
    assert (bench.root / "cache" / "tag-ledger.json").exists()


def test_pinned_heads_reproduce_the_manifest_byte_for_byte(bench: Bench, tmp_path: Path) -> None:
    first, again = tmp_path / "first.json", tmp_path / "again.json"
    assert bench.tasks(first)[0] == 0
    pins = [f"example={bench.example_head}", f"external={bench.external_head}"]
    assert bench.tasks(again, at=pins, cache_dir=tmp_path / "fresh")[0] == 0
    assert first.read_bytes() == again.read_bytes()


def test_frozen_rules_are_reported_as_usable(bench: Bench, tmp_path: Path) -> None:
    document = bench.rules_document()
    document["status"] = "frozen"
    rules = tmp_path / "frozen.yaml"
    rules.write_text(yaml.safe_dump(document), encoding="utf-8")
    code, output = bench.tasks(tmp_path / "tasks.json", rules=rules)
    assert code == 0
    assert output.endswith("(rules v1, frozen: may be used for evaluation).\n")


@pytest.mark.parametrize(
    ("kwargs", "code", "message"),
    [
        ({"at": ["example=abc"]}, 2, "--at 'example=abc': expected ID=COMMIT"),
        ({"at": ["spare=" + "0" * 40]}, 1, "error: pins name sources the rules do not use"),
    ],
)
def test_tasks_refuse_bad_pins(
    bench: Bench, tmp_path: Path, kwargs: dict[str, Any], code: int, message: str
) -> None:
    found, output = bench.tasks(tmp_path / "tasks.json", **kwargs)
    assert (found, output.startswith(message)) == (code, True), output
    assert not (tmp_path / "tasks.json").exists()


def test_tasks_refuse_rules_naming_a_disabled_source(bench: Bench, tmp_path: Path) -> None:
    document = bench.rules_document()
    document["tasks"]["categories"]["spare"] = "physics"
    rules = tmp_path / "rules.yaml"
    rules.write_text(yaml.safe_dump(document), encoding="utf-8")
    code, output = bench.tasks(tmp_path / "tasks.json", rules=rules)
    assert code == 1
    assert output.startswith("error: the rules name disabled sources")


def test_tasks_report_invalid_inputs(bench: Bench, tmp_path: Path) -> None:
    registry = bench.registry()
    registry["sources"][0]["url"] = "http://github.com/example/Example.git"
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump(registry), encoding="utf-8")
    code, output = bench.tasks(tmp_path / "tasks.json", config=config)
    assert code == 1
    assert output.startswith(f"{config.as_posix()}: invalid\n")

    rules = tmp_path / "rules.yaml"
    rules.write_text(yaml.safe_dump({**bench.rules_document(), "status": "accepted"}), "utf-8")
    code, output = bench.tasks(tmp_path / "tasks.json", rules=rules)
    assert code == 1
    assert output.splitlines()[0] == f"{rules.as_posix()}: invalid"
    assert output.splitlines()[1].startswith("  status: ")


def reuse_inputs(bench: Bench, tmp_path: Path, *labels: dict[str, Any]) -> tuple[Path, Path]:
    document = bench.rules_document()
    document["tasks"]["external_reuse"] = {
        "category": "external",
        "sources": ["example"],
        "reference": "external",
        "set_aside_percent": 99,
    }
    rules = tmp_path / "reuse-rules.yaml"
    rules.write_text(yaml.safe_dump(document), encoding="utf-8")
    path = tmp_path / "labels.yaml"
    raw = {"schema_version": 1, "reference": "external", "labels": list(labels)}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return rules, path


def test_tasks_report_external_reuse_labelling(bench: Bench, tmp_path: Path) -> None:
    unknown = {
        "task": "example-000000000000",
        "relevant": False,
        "modules": [],
        "note": "Not a set-aside task.",
        "labelled_by": "Tester",
        "labelled_on": "2026-12-04",
    }
    rules, labels = reuse_inputs(bench, tmp_path, unknown)
    out_path = tmp_path / "tasks.json"
    code, output = bench.tasks(out_path, rules=rules, labels_path=labels)
    assert code == 0, output
    manifest = load_task_manifest(out_path)
    assert manifest.external_reuse is not None
    statuses = {status.split: status for status in manifest.external_reuse.splits}
    # Both example tasks are set aside. feat: b's parent predates the reference; feat: c's
    # does not, so it waits for a label.
    assert dict(manifest.sources[0].set_aside) == {"train": 0, "development": 1, "test": 1}
    queued = statuses["test"].next[0].task
    assert output.splitlines()[1:] == [
        "  eligible   train 0, development 1, test 1",
        "  set aside  train 0, development 1, test 1, for external reuse labelling",
        "  excluded   none",
        output.splitlines()[4],
        "  eligible   train 0, development 0, test 0",
        "  excluded   no_parent 1, unaudited_parent 1",
        "  buildable  1 commit(s) may be built",
        "external: set-aside example tasks labelled as reusing external "
        f"(head {bench.external_head[:12]})",
        "  train: drew 0 of 0; 0 set aside, 0 without a reference, 0 labelled, 0 relevant",
        "  development: drew 0 of 2; 1 set aside, 1 without a reference, 0 labelled, 0 relevant",
        "  test: drew 0 of 3; 1 set aside, 0 without a reference, 0 labelled, 0 relevant",
        f"    stopped at {queued}, which needs a label (1 listed in the manifest)",
        "  warning: no set-aside task with a reference is example-000000000000; its label is "
        "unused",
        f"Wrote 0 task(s) to {out_path.as_posix()} (rules v1, proposed: a draft, not for "
        "evaluation).",
    ]
    assert manifest.external_reuse.labels is not None


def test_tasks_report_invalid_labels(bench: Bench, tmp_path: Path) -> None:
    rules, labels = reuse_inputs(bench, tmp_path)
    labels.write_text("schema_version: 2\n", encoding="utf-8")
    code, output = bench.tasks(tmp_path / "tasks.json", rules=rules, labels_path=labels)
    assert code == 1
    assert output.splitlines()[0] == f"{labels.as_posix()}: invalid"
    assert not (tmp_path / "tasks.json").exists()
    # Rules without an external_reuse section never read the labels.
    assert bench.tasks(tmp_path / "plain.json", labels_path=labels)[0] == 0


def test_tasks_refuse_a_corrupt_ledger(bench: Bench, tmp_path: Path) -> None:
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "tag-ledger.json").write_text("[]", encoding="utf-8")
    code, output = bench.tasks(tmp_path / "tasks.json", cache_dir=tmp_path / "cache")
    assert code == 1
    assert output.endswith("delete it to start a new ledger\n")


# --- benchmark baseline-a ----------------------------------------------------------------


def test_baseline_a_runs_and_reports_its_digest(bench: Bench, tmp_path: Path) -> None:
    out_path = tmp_path / "baseline.json"
    code, output = bench.baseline(out_path)
    assert code == 0, output
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert [corpus["source"] for corpus in report["corpus"]] == ["example", "external"]
    lines = output.splitlines()
    assert lines[0] == (
        f"example: {bench.example_head[:12]}, 4 file(s), "
        f"{report['corpus'][0]['bytes']} bytes, 3 declaration(s), 0 skipped"
    )
    assert lines[2] == f"Ran 2 smoke query(s); wrote {out_path.as_posix()}."
    assert lines[3] == f"digest {report['digest']}"
    assert len(report["results"][0]["hits"]) == 5

    code, output = bench.baseline(tmp_path / "again.json", expect=report["digest"])
    assert code == 0, output
    code, output = bench.baseline(tmp_path / "other.json", expect="sha256:" + "0" * 64)
    assert code == 1
    assert output.endswith(f"does not reproduce the expected digest sha256:{'0' * 64}.\n")


def test_baseline_a_searches_only_the_named_sources_at_their_pins(
    bench: Bench, tmp_path: Path
) -> None:
    out_path = tmp_path / "baseline.json"
    pin = f"example={bench.example_head}"
    assert bench.baseline(out_path, only=["example"], at=[pin])[0] == 0
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert [corpus["commit"] for corpus in report["corpus"]] == [bench.example_head]


@pytest.mark.parametrize(
    ("kwargs", "code", "message"),
    [
        ({"only": ["spare"]}, 2, "--source spare: no enabled source has that ID"),
        (
            {"at": ["example"]},
            2,
            "--at 'example': expected ID=COMMIT, with a full 40-digit commit SHA",
        ),
        ({"k": 0}, 1, "error: k must be between 1 and 1000"),
    ],
)
def test_baseline_a_refuses_bad_arguments(
    bench: Bench, tmp_path: Path, kwargs: dict[str, Any], code: int, message: str
) -> None:
    found, output = bench.baseline(tmp_path / "baseline.json", **kwargs)
    assert (found, output.splitlines()[0]) == (code, message)
    assert not (tmp_path / "baseline.json").exists()


def test_baseline_a_reports_invalid_inputs(bench: Bench, tmp_path: Path) -> None:
    config = tmp_path / "sources.yaml"
    config.write_text("sources: [", encoding="utf-8")
    code, output = bench.baseline(tmp_path / "baseline.json", config=config)
    assert (code, output.splitlines()[0]) == (1, f"{config.as_posix()}: invalid")

    queries = tmp_path / "queries.yaml"
    queries.write_text(yaml.safe_dump({**bench.query_document(), "split": "test"}), "utf-8")
    code, output = bench.baseline(tmp_path / "baseline.json", queries=queries)
    assert (code, output.splitlines()[0]) == (1, f"{queries.as_posix()}: invalid")

    document = bench.query_document()
    document["queries"][1]["sources"] = ["nowhere"]
    queries.write_text(yaml.safe_dump(document), encoding="utf-8")
    code, output = bench.baseline(tmp_path / "baseline.json", queries=queries)
    assert (code, output) == (
        1,
        f"{queries.as_posix()}: queries name sources the registry lacks: nowhere\n",
    )


# --- dispatch ----------------------------------------------------------------------------


def test_main_dispatches_the_benchmark_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = (tmp_path / "absent.yaml").as_posix()
    out = (tmp_path / "out.json").as_posix()
    assert main(["benchmark", "tasks", "--config", missing, "--out", out]) == 1
    assert (
        main(["benchmark", "baseline-a", "--config", missing, "--queries", missing, "--out", out])
        == 1
    )
    assert capsys.readouterr().out.count(f"{missing}: invalid") == 2


def test_benchmark_needs_a_subcommand(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["benchmark"])
    assert exit_info.value.code == 2
    assert "SUBCOMMAND" in capsys.readouterr().err
