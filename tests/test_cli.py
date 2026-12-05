from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys

from indexer.cli import main
from indexer.inspect_trees import main as inspect_main


def test_help_entrypoints() -> None:
    venv_bin = Path(sys.executable).parent / "ontograph"
    p1 = subprocess.run([str(venv_bin), "--help"], capture_output=True, text=True, check=False)
    assert p1.returncode == 0
    assert "index" in p1.stdout

    p2 = subprocess.run(
        [sys.executable, "-m", "indexer", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p2.returncode == 0
    assert "doctor" in p2.stdout


def test_doctor_command(capsys) -> None:
    rc = main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 0
    for lang in ("python", "javascript", "typescript", "tsx", "java", "go", "cpp", "rust"):
        assert lang in out
    assert "INVALID_NODES" not in out


def test_index_stats_query_and_sample_edges(copy_fixture, tmp_path: Path, capsys) -> None:
    repo = copy_fixture("python", with_git=True)
    db = tmp_path / "cli.db"

    rc = main(["index", str(repo), "--db", str(db), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["noop"] is False
    assert payload["files_total"] == 7

    rc = main(["index", str(repo), "--db", str(db), "--json"])
    assert rc == 0
    payload2 = json.loads(capsys.readouterr().out)
    assert payload2["noop"] is True

    rc = main(["stats", str(repo), "--db", str(db), "--json"])
    assert rc == 0
    stats_data = json.loads(capsys.readouterr().out)
    assert stats_data["edges_by_type"]["DEFINES"] > 0
    assert stats_data["edges_by_type"]["IMPORTS"] > 0
    assert stats_data["edges_by_type"]["CALLS"] > 0
    assert stats_data["resolution"]["imports_resolved_pct"] > 0

    assert main(["query", str(repo), "callers", "clean", "--db", str(db)]) == 0
    assert "app.py:" in capsys.readouterr().out

    assert main(["query", str(repo), "callees", "inner", "--db", str(db)]) == 0
    assert "utils.py:" in capsys.readouterr().out

    assert main(["query", str(repo), "functions-in", "utils.py", "--db", str(db)]) == 0
    assert "clean" in capsys.readouterr().out

    assert main(["query", str(repo), "imports-of", "app.py", "--db", str(db)]) == 0
    assert "utils.py:1" in capsys.readouterr().out

    assert main(["query", str(repo), "importers-of", "utils.py", "--db", str(db)]) == 0
    assert "app.py:1" in capsys.readouterr().out

    assert main(["query", str(repo), "cochange", "app.py", "--db", str(db)]) == 0
    capsys.readouterr()

    assert main(["query", str(repo), "callers", "shared_op", "--db", str(db)]) == 0
    multi = capsys.readouterr().out
    assert "--pick N" in multi
    assert "[1]" in multi and "[2]" in multi

    assert main(["query", str(repo), "callers", "shared_op", "--pick", "1", "--db", str(db)]) == 0
    capsys.readouterr()

    assert main(["query", str(repo), "callers", "shared_op", "--pick", "99", "--db", str(db)]) == 1
    assert "error:" in capsys.readouterr().err

    assert main(["sample-edges", str(repo), "--db", str(db), "--n", "3", "--seed", "42"]) == 0
    s1 = capsys.readouterr().out
    assert main(["sample-edges", str(repo), "--db", str(db), "--n", "3", "--seed", "42"]) == 0
    s2 = capsys.readouterr().out
    assert s1 == s2
    assert "tier=" in s1


def test_handcheck_noninteractive_and_resume(copy_fixture, tmp_path: Path, monkeypatch, capsys) -> None:
    repo = copy_fixture("python")
    db = tmp_path / "hc.db"
    out_json = tmp_path / "hc_results.json"
    assert main(["index", str(repo), "--db", str(db), "--no-cochange"]) == 0
    capsys.readouterr()

    monkeypatch.setattr("sys.stdin", io.StringIO("y\nn\ns\nq\n"))
    rc = main(
        [
            "handcheck",
            str(repo),
            "--db",
            str(db),
            "--n",
            "5",
            "--language",
            "python",
            "--seed",
            "1",
            "--out",
            str(out_json),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "overall: 1 / 2 (50.0%)" in out
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert [r["verdict"] for r in saved] == ["yes", "no", "skip"]

    (repo / "utils.py").unlink()
    monkeypatch.setattr("sys.stdin", io.StringIO("q\n"))
    rc2 = main(
        [
            "handcheck",
            str(repo),
            "--db",
            str(db),
            "--n",
            "5",
            "--language",
            "python",
            "--seed",
            "1",
            "--out",
            str(out_json),
        ]
    )
    assert rc2 == 0
    capsys.readouterr()


def test_inspect_trees_cli(copy_fixture, capsys) -> None:
    repo = copy_fixture("python")
    rc = inspect_main([str(repo / "utils.py"), "--summary"])
    assert rc == 0
    assert "function_definition:" in capsys.readouterr().out

    rc2 = inspect_main([str(repo / "utils.py"), "--fields", "--max-depth", "3"])
    assert rc2 == 0
    assert "field=name" in capsys.readouterr().out


def test_missing_repo_returns_exit_code_1(tmp_path: Path, capsys) -> None:
    rc = main(["index", str(tmp_path / "does_not_exist")])
    assert rc == 1
    assert "error:" in capsys.readouterr().err
