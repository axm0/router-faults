"""Breaks the code on purpose, one small change at a time, in a copy, and checks that the tests notice each one.

python tests/break_it.py
"""
import pathlib, shutil, subprocess, sys, tempfile
ROOT = pathlib.Path(__file__).resolve().parent.parent
BREAKS = [      # file, what is there, what to put instead, test file that has to fail
    ("counting.py", 'if status != 200: return f"http {status}"', "", "test_counting.py"),
    ("counting.py", 'text.count(\'"delta"\') < TOKENS', "False", "test_counting.py"),
    ("counting.py", 'd = [r for r in rows if r["phase"] == "fault"]', "d = rows", "test_counting.py"),
    ("counting.py", "failed=len(lost)", "failed=len(why)", "test_counting.py"),
    ("counting.py", "failed=len(lost)", "failed=max(0, len(lost) - 1)", "test_counting.py"),
    ("counting.py", 'r["at"] >= t_on - 1 for r in pre', 'r["at"] >= t_on for r in pre', "test_counting.py"),
    ("counting.py", "sum(x > 1 for x in good)", 'sum(r["took"] > 1 for r in d)', "test_counting.py"),
    ("matrix.py", "min(v)} to {max(v)", "max(v)} to {min(v)", "test_tables.py"),
    ("matrix.py", 'if r["tag"] or "error" in r', 'if "error" in r', "test_tables.py"),
    ("REPORT.md", "| `hang` | cache_aware | 14 to 17 |", "| `hang` | cache_aware | 13 to 17 |", "test_tables.py"),
    ("events.py", r"\w+ -> open\b", r"closed -> open\b", "test_events.py"),
    ("events.py", "- busy - down", "- busy", "test_events.py"),
    ("events.py", '"free": busy.discard, ', "", "test_events.py"),
    ("router-events.jsonl", '"tag": "extra1-fast1", "fault": "hang", "rep": 1, "opened": 0}\n{"version": "vllm-main"', '"tag": "extra1-fast1", "fault": "hang", "rep": 1, "opened": 1}\n{"version": "vllm-main"', "test_events.py"),
    ("worker.py", 'if mode != "hang": gauge, last_step', "gauge, last_step", "test_worker.py"),
    ("worker.py", "mine % 2", "served % 2", "test_worker.py"),
    ("gate.py", "if progress and (not is_sse(resp) or events.feed(chunk)):", "if progress:", "test_live_stall.py"),
    ("gate.py", "if len(late) < self.count or now - s.last_token <= limit: continue", "if len(late) < self.count: continue", "test_gate.py"),
    ("gate.py", "sum(n for _, n, _ in s.waiting.values())", "max((n for _, n, _ in s.waiting.values()), default=0)", "test_gate.py"),
    ("gate.py", "s.last_token = self.clock(); s.left = 0;", "s.last_token = self.clock();", "test_gate.py"),
    ("gate.py", "max(t, s.last_token))", "t)", "test_gate.py"),
    ("gate.py", "max(t, s.last_token))", "now)", "test_gate.py"),
    ("gate.py", "if w and x[0] > w[0]]", "]", "test_gate.py"),
    ("gate.py", "s.quit.append(w[:2])", "pass", "test_gate.py"),
    ("gate.py", "min(now - t, now - s.last_token) > limit", "now - s.last_token > limit", "test_gate.py"),
    ("gate.py", "if 2 * (sum(p.out for p in self.servers) + 1) > len(self.servers): continue", "", "test_gate.py"),
    ("gate.py", "judged = r.path.endswith(ANSWERS) and bool(", "judged = bool(", "test_gate.py"),
    ("gate.py", "if s.probe is not None or now < s.retry_at: return None", "if now < s.retry_at: return None", "test_gate.py"),
]
missed = 0
for name, old, new, test in BREAKS:
    with tempfile.TemporaryDirectory() as t:
        copy = pathlib.Path(t) / "x"; shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".venv", ".git", "logs", "__pycache__")); f = copy / name; s = f.read_text()
        assert s.count(old) == 1, (name, old); f.write_text(s.replace(old, new))
        z = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", f"tests/{test}"], cwd=copy, capture_output=True, text=True)
        hit = z.returncode == 1; missed += not hit; print("noticed" if hit else "MISSED ", name, "|", old[:60], "->", new[:40] or "(removed)", flush=True)
print(f"{len(BREAKS) - missed} of {len(BREAKS)} noticed"); sys.exit(bool(missed))
