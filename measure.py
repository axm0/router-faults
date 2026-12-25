"""How long a prompt a server reads in 3 seconds, and how many requests a second four servers take. For pod.sh, before any counted run.

python measure.py FILE      writes CAPACITY and WORDS to FILE, every step to results-cards-measured.jsonl
"""
import json, os, pathlib, random, statistics, subprocess, sys, time, urllib.request
import real
HERE = pathlib.Path(__file__).resolve().parent; OUT = os.environ.get("MEASURED", str(HERE / "results-cards-measured.jsonl")); MOST = int(os.environ.get("MOST_WORDS", 7500))      # about 30,000 tokens

def first(port, words):
    """Seconds to the first token of one long prompt on an idle server, and its tokens."""
    text = " ".join(str(random.randrange(1000)) for _ in range(words)); body = dict(model="m", stream=True, stream_options=dict(include_usage=True), max_tokens=4, ignore_eos=True, messages=[dict(role="user", content=text)])
    t = time.monotonic(); took = tokens = None
    with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=60) as r:
        for l in r:
            if l.startswith(b"data: {"):
                d = json.loads(l[6:])
                if took is None and d["choices"] and d["choices"][0]["delta"].get("content"): took = time.monotonic() - t
                if d.get("usage"): tokens = d["usage"]["prompt_tokens"]
    return took or time.monotonic() - t, tokens
def note(row): print(json.dumps(row), flush=True); open(OUT, "a").write(json.dumps(row) + "\n")

def main(path):
    first(real.PORTS[0], 1000); n = 2000; long = statistics.median(first(p, n)[0] for p in real.PORTS)
    tried = {}
    for _ in range(4):      # step towards 3 seconds
        n = max(200, min(MOST, round(n * 3 / long, -2))); got = [first(p, int(n)) for p in real.PORTS]; long = tried[n] = statistics.median(x[0] for x in got); note(dict(words=int(n), tokens=got[0][1], first_token=[round(x[0], 2) for x in got]))
        if n == MOST or abs(long - 3) < .3: break
    n = min(tried, key=lambda k: abs(tried[k] - 3)); rate, best = float(os.environ.get("FROM_RATE", 40)), 0
    while True:
        r = json.loads(subprocess.run([sys.executable, str(HERE / "run.py"), "--router", "direct", "--engine", "real", "--fault", "none", "--words", "100", "--rate", str(round(rate)), "--warm", "5", "--secs", "30", "--after", "1", "--tag", "measure", "--port", "9100", *os.environ.get("DRY", "").split()],
            capture_output=True, text=True, check=True).stdout.splitlines()[-1]); note(r)
        lost = "error" in r or r["failed"] + r["before_failed"] + r["caught"] + r["after_failed"]
        if lost or r["first_fault"] is None or r["first_fault"] > float(os.environ.get("MOST_FIRST", .5)): why = "servers"; break
        if r["lag_max"] > .25: why = "the sender was late, so this is the limit of the test program"; break
        best = round(rate); rate *= 1.25
    if not best: sys.exit("the servers cannot take the lowest rate")
    note(dict(capacity=best, words=int(n), stopped_by=why)); pathlib.Path(path).write_text(f"CAPACITY={best}\nWORDS={int(n)}\n")
if __name__ == "__main__": main(sys.argv[1])
