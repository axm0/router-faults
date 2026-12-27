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
    text = (pathlib.Path(check_readme.HERE) / "REPORT.md").read_text(); p = tmp_path / "x.md"
    for a, b in (("| `hang` | round_robin | 150 | 150 |", "| `hang` | round_robin | 150 | 151 |"), ("## Not proven\n", "## Not proven\n- It lost 77 requests.\n")):
        assert a in text; p.write_text(text.replace(a, b)); assert check_readme.main(p)

def test_overview_matches_report(tmp_path):
    text = (check_readme.HERE / "README.md").read_text()
    assert "| Failed, of 600 | 150 |" in text
    altered = tmp_path / "summary.md"
    altered.write_text(text.replace("| Failed, of 600 | 150 |", "| Failed, of 600 | 149 |"))
    assert check_readme.main(summary=altered)

def cards(**change):
    """Made-up results in which the gate passes everything. change: (tag, fault) -> fields to set."""
    import judge
    rows = []
    def add(tag, fault, n=3, **k):
        for v in ("vllm-main", "smg-main"):
            for rep in range(1, n + 1): rows.append(dict(dict(tag=tag, version=v, fault=fault, rep=rep, sent=600, failed=0, first_fault=.05, back_after=1.0, gate_events=[]), **k))
    for f in ("hang", "frozen"): add("pod1-default", f, failed=150); add("pod1-health", f, failed=50); add("pod1-req3", f, failed=20, back_after=None); add("pod1-v3", f)
    for n in ("v3", "default"):
        add(f"pod2-{n}-longblock", "none", 6, failed=30); add(f"pod2-{n}-long", "none"); add(f"pod4-{n}", "none"); add(f"pod5-{n}", "slow", failed=150)
        for s in (50, 70, 90): add(f"pod3-{n}-load{s}", "none")
    for s in (50, 70, 90): add(f"pod3-default-load{s}", "hang", failed=150); add(f"pod3-health-load{s}", "hang", failed=50); add(f"pod3-v3-load{s}", "hang", failed=0 if s < 90 else 400)
    for (tag, fault), k in change.get("change", {}).items():
        hit = [r for r in rows if (r["tag"], r["fault"]) == (tag, fault)]; assert hit
        hit[0].update(k) if k else rows.remove(hit[0])
    out = []; return judge.judge_cards(rows, out.append), "\n".join(l for l in out if l.startswith("FAIL"))

def test_the_rule_for_one_card_per_server():
    assert cards()[0]
    for (tag, fault), k, text in (
        (("pod1-v3", "hang"), dict(failed=7), "1. "), (("pod1-v3", "frozen"), dict(back_after=None), "2. "), (("pod1-v3", "frozen"), dict(back_after=15.1), "2. "), (("pod1-health", "hang"), dict(failed=0), "1. "),
        (("pod4-v3", "none"), dict(failed=1), "3. "), (("pod5-v3", "slow"), dict(gate_events=[[1.0, 0, "out"]]), "4. "), (("pod2-v3-longblock", "none"), dict(failed=31), "5. "), (("pod2-v3-long", "none"), None, "missing"),
        (("pod3-v3-load70", "hang"), dict(failed=7), "6. "), (("pod3-v3-load90", "none"), dict(failed=1), "6. "), (("pod3-v3-load50", "none"), dict(gate_events=[[1.0, 2, "out"]]), "6. ")):
        good, said = cards(change={(tag, fault): k}); assert not good and text in said, (tag, fault, k, said)
    for k in (dict(engine="vllm"), dict(secs=10)): good, said = cards(change={("pod1-v3", "hang"): k}); assert not good and "missing" in said      # fake servers and trial runs do not count
