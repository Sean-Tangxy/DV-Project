"""Tests for `.traceatlas/atlasignore` view-layer exclusion rules."""
from pathlib import Path

from traceatlas.bundle_adapter import apply_atlasignore, is_atlas_ignored, load_atlasignore


def test_atlasignore_matching_and_negation():
    patterns = [
        "docs/",
        "reports/",
        "*.tmp",
        "!docs/important.md",
    ]
    assert is_atlas_ignored("docs/prototype_inventory.md", patterns)
    assert is_atlas_ignored("docs/sub/notes.md", patterns)
    assert is_atlas_ignored("reports/handoffs/phase-01.md", patterns)
    assert is_atlas_ignored("cache/data.tmp", patterns)
    assert not is_atlas_ignored("docs/important.md", patterns)
    assert not is_atlas_ignored("descent/combat.py", patterns)
    assert not is_atlas_ignored("tests/test_combat_rules.py", patterns)


def test_load_atlasignore_ignores_comments_and_blanks(tmp_path: Path):
    state_dir = tmp_path / ".traceatlas"
    state_dir.mkdir()
    (state_dir / "atlasignore").write_text(
        "# Ignore docs and handoff reports\n\ndocs/\nreports/\n  # comment\n*.bak\n",
        encoding="utf-8",
    )
    assert load_atlasignore(state_dir) == ["docs/", "reports/", "*.bak"]


def test_apply_atlasignore_filters_bundle_without_dropping_kept_files():
    bundle = {
        "subdirs": ["descent", "docs", "reports", "reports/handoffs", "tests"],
        "dataset": {
            "mapFiles": {
                "descent/combat.py": {"kind": "product"},
                "docs/prototype_test_catalog.md": {"kind": "test"},
                "reports/handoffs/phase-01.md": {"kind": "product"},
                "tests/test_combat.py": {"kind": "test"},
            },
            "fileLifetimes": {
                "descent/combat.py": {"created": "2026-12-05T00:00:00Z"},
                "docs/prototype_test_catalog.md": {"created": "2026-12-05T00:00:00Z"},
            },
            "testSources": {
                "tests/test_combat.py": "def test_ok(): assert True",
                "docs/prototype_test_catalog.md": "# catalog",
            },
            "references": [
                {"id": "ref_0", "source": "tests/test_combat.py", "target": "descent/combat.py", "evidence": []},
                {"id": "ref_1", "source": "tests/test_combat.py", "target": "docs/prototype_test_catalog.md", "evidence": []},
            ],
            "events": [
                {"id": "e1", "type": "fileChange", "files": [{"path": "docs/prototype_test_catalog.md"}]},
                {"id": "e2", "type": "fileChange", "files": [{"path": "descent/combat.py"}, {"path": "reports/handoffs/phase-01.md"}]},
                {"id": "e3", "type": "turnStart", "files": []},
            ],
        },
        "writes": {
            "t1": [["2026-12-05T00:00:00Z", "docs/prototype_test_catalog.md"]],
            "t2": [["2026-12-05T00:01:00Z", "descent/combat.py"], ["2026-12-05T00:01:01Z", "reports/handoffs/phase-01.md"]],
        },
        "symbolEvidence": {
            "edits": {
                "e1": {"docs/prototype_test_catalog.md": []},
                "e2": {"descent/combat.py": ["apply_action"], "reports/handoffs/phase-01.md": []},
            },
            "inventories": {
                "descent/combat.py": [],
                "docs/prototype_test_catalog.md": [],
            },
        },
        "pytestDepth": {
            "catalog": [
                ["tests/test_combat.py::test_ok", 1, {"descent/combat.py": [1, "apply_action"], "docs/prototype_test_catalog.md": [1, "x"]}, "v1"],
            ],
            "runs": {},
            "claims": [],
        },
    }

    filtered = apply_atlasignore(bundle, ["docs/", "reports/"])
    assert sorted(filtered["dataset"]["mapFiles"]) == ["descent/combat.py", "tests/test_combat.py"]
    assert list(filtered["dataset"]["fileLifetimes"]) == ["descent/combat.py"]
    assert list(filtered["dataset"]["testSources"]) == ["tests/test_combat.py"]
    assert len(filtered["dataset"]["references"]) == 1
    assert filtered["dataset"]["references"][0]["target"] == "descent/combat.py"
    assert [e["id"] for e in filtered["dataset"]["events"]] == ["e2", "e3"]
    assert [f["path"] for f in filtered["dataset"]["events"][0]["files"]] == ["descent/combat.py"]
    assert list(filtered["writes"]) == ["t2"]
    assert filtered["writes"]["t2"] == [["2026-12-05T00:01:00Z", "descent/combat.py"]]
    assert list(filtered["symbolEvidence"]["edits"]) == ["e2"]
    assert list(filtered["symbolEvidence"]["edits"]["e2"]) == ["descent/combat.py"]
    assert list(filtered["symbolEvidence"]["inventories"]) == ["descent/combat.py"]
    assert list(filtered["pytestDepth"]["catalog"][0][2]) == ["descent/combat.py"]
    assert filtered["subdirs"] == ["descent", "tests"]
