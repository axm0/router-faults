"""The tables, and the check of the README."""
import json, pathlib
import check_readme, matrix

def row(version, policy, fault, rep, failed, **k): return dict(dict(version=version, engine="vllm", policy=policy, fault=fault, tag="", rep=rep, sent=600, failed=failed, over_1s=0), **k)

def test_span():
    assert matrix.span([3, 1, 2]) == "1 to 3" and matrix.span([5, 5]) == "5" and matrix.span([None, 4]) == "4" and matrix.span([]) == "-"

def test_short_table(tmp_path, monkeypatch, capsys):
    rows = [row("a", "round_robin", "hang", i, n) for i, n in enumerate((150, 148, 149))] + [row("b", "round_robin", "hang", 1, 7), row("a", "round_robin", "slow", 1, 0, over_1s=42)]
    rows += [row("a", "round_robin", "hang", 9, 999, tag="long"), row("a", "round_robin", "hang", 8, 999, error="router not ready")]      # neither belongs in it
    (tmp_path / "r").write_text("".join(json.dumps(r) + "\n" for r in rows)); monkeypatch.setattr(matrix, "OUT", str(tmp_path / "r")); matrix.short(); out = capsys.readouterr().out
    assert "| Fault | Policy | a | b |" in out and "| `hang` | round_robin | 148 to 150 | 7 |" in out and "| `slow` | round_robin | 42 | - |" in out and "999" not in out

def test_readme_agrees_with_the_raw_results(): assert not check_readme.main()

def test_a_wrong_number_is_noticed(tmp_path, capsys):
    text = (pathlib.Path(check_readme.HERE) / "README.md").read_text(); p = tmp_path / "x.md"
    for a, b in (("| `hang` | round_robin | 150 | 150 |", "| `hang` | round_robin | 150 | 151 |"), ("## Not proven\n", "## Not proven\n- It lost 77 requests.\n")):
        assert a in text; p.write_text(text.replace(a, b)); assert check_readme.main(p)
