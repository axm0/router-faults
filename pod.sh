#!/bin/bash
# Real vLLM with a larger model and one graphics card per server, on a Linux computer with four cards. judge.py says what the gate has to show.
# bash pod.sh setup       vLLM, the model and this harness in $DIR (about 30 GB)
# bash pod.sh measure     how long a prompt it reads in 3 seconds, and the capacity. Written to measured.env, used by all runs
# bash pod.sh 1 to 7      one series of runs, finished runs are skipped. The servers stay up for the next one
# bash pod.sh extra       runs that are reported and not judged, see EXTRA in matrix.py
# bash pod.sh stop        stops the servers
# Needs SMG_BIN and VLLM_ROUTER_BIN. HARDWARE is text that is stored with each run. DRY is for trying it out, see matrix.py.
cd "$(dirname "$0")"; HERE=$PWD; DIR=${DIR:-$HERE/cards}; mkdir -p "$DIR"; UV=${UV:-uv}
REPO=${REPO:-Qwen/Qwen2.5-7B-Instruct}; REV=${REV:-a09a35458c702b33eeacc393d103063234e8bc28}
export VLLM=${VLLM:-$DIR/venv/bin/vllm} MODEL=${MODEL:-$DIR/model} MODEL_NAME=${MODEL_NAME:-$REPO} CARDS=${CARDS-0,1,2,3} CPUS=${CPUS-} MAX_LEN=${MAX_LEN:-32768} TEMPLATE=${TEMPLATE:-own} EAGER=${EAGER-} REAL_DIR=$DIR/run HARDWARE
export OUT=${OUT:-results-cards.jsonl} JOBS=1; PY=${PY:-$DIR/venv/bin/python}; say() { echo "$(date -u +%T) $*" | tee -a "$DIR/progress.log"; }
up() { for p in 9601 9602 9603 9604; do [ -s "$DIR/run/$p.pid" ] && curl -sf -m 5 -o /dev/null "http://127.0.0.1:$p/health" || return 1; done; }
start() { for i in 1 2 3; do up && return; keep; say "starting the servers"; $PY real.py start && return; say "servers did not start, try $i"; done; keep; return 1; }
keep() { local d="$DIR/broken-$(date -u +%H%M%S)"; $PY real.py stop; mkdir -p "$d"; mv "$DIR"/run/*.log "$d/" 2>/dev/null || rmdir "$d"; }      # the logs of a broken start
series() {      # NAME TAGS: up to 6 tries, the servers are started again when one is gone
  local i left
  for n in 1 2 3 4 5 6; do
    start || { say "$1 gave up"; return 1; }
    TAGS=$2 $PY matrix.py checks smg-main=smg:$SMG_BIN vllm-main=vllm:$VLLM_ROUTER_BIN > "$DIR/$1-$n.txt" 2>&1; say "$1 try $n: $(head -n 1 "$DIR/$1-$n.txt")"
    grep -q "FAILED" "$DIR/$1-$n.txt" && { say "$1: $(grep -c FAILED "$DIR/$1-$n.txt") failed"; keep; continue; }
    left=$(TAGS=$2 MINUTES=0 $PY matrix.py checks smg-main=smg:$SMG_BIN vllm-main=vllm:$VLLM_ROUTER_BIN | head -n 1); [ "$left" = "0 runs to do" ] && { say "$1 done"; return; }
  done; say "$1 not finished: $left"; return 1; }
load() { echo "pod3-default-load$1 pod3-health-load$1 pod3-v2-load$1 pod3-v3-load$1"; }
trap 'exit 1' INT TERM
case $1 in
  setup) $UV venv -q --python 3.12 "$DIR/venv" && $UV pip install -q --python "$DIR/venv/bin/python" vllm==0.35.0 torch==2.14.0 transformers==5.25.1 aiohttp==3.14.5 huggingface_hub || exit 1
    "$PY" -c "import sys; from huggingface_hub import snapshot_download as d; d('$REPO', revision='$REV', local_dir=sys.argv[1])" "$MODEL"; exit;;
  measure) start && $PY measure.py "$DIR/measured.env"; exit;;
  stop) $PY real.py stop; exit;;
esac
[ -x "$SMG_BIN" ] && [ -x "$VLLM_ROUTER_BIN" ] && . "$DIR/measured.env" || { echo "SMG_BIN, VLLM_ROUTER_BIN or measured.env is missing"; exit 1; }; export CAPACITY WORDS
case $1 in 1) series stuck "pod1*";; 2) series long "pod2*";; 3) series load70 "$(load 70)";; 4) series delay "pod4*";; 5) series load50 "$(load 50)";; 6) series load90 "$(load 90)";; 7) series slow "pod5*";; extra) export OUT=results-cards-extra.jsonl; for n in ${EXTRA:-1 2 3 4 5 6 7 8 9 10 11}; do series extra$n "extra$n*"; done;; *) echo "no series $1"; exit 1;; esac
