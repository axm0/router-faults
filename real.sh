#!/bin/bash
# The runs with real vLLM servers. Finished runs are skipped and nothing new starts after MINUTES, so it can be repeated until done.
# VLLM=/path/to/vllm MODEL=/path/to/model bash real.sh affinity vllm-main=/path/to/vllm-router ...
# VLLM=/path/to/vllm MODEL=/path/to/model bash real.sh faults vllm-main=vllm:/path/to/vllm-router smg-main=smg:/path/to/smg ...
# GPU=1 puts all four servers on one graphics card. For faults add MODES=gpu, or MODES=gpu-scaleout for --enable-scale-out.
# TAGS picks other runs from matrix.py, "mitreal*" for the ones with gate.py.
cd "$(dirname "$0")"; PY=${PY:-python}; MINUTES=${MINUTES:-600}; stop=$((SECONDS + ${MINUTES%.*} * 60)); what=$1; shift
trap '$PY real.py stop' EXIT; trap 'exit 1' INT TERM
if [ "$what" = faults ]; then
  $PY real.py start "$MODES" || exit 1
  MINUTES=$(( (stop - SECONDS) / 60 )) TAGS=${TAGS:-real${MODES:+-$MODES}} JOBS=1 OUT=${OUT:-results-real.jsonl} $PY matrix.py checks "$@"; exit
fi
export OUT=${OUT:-results-affinity.jsonl}; touch "$OUT"; up=
for mode in ${MODES:-stock scaleout}; do for rep in ${REPS:-1 2 3}; do for route in ${ROUTES:-chat tools completions}; do for x in "$@"; do
  name=${x%%=*}; key="{\"version\": \"$name\", \"server\": \"real${GPU:+-gpu}\", \"render\": \"$mode\", \"route\": \"$route\", \"policy\": \"${POLICY:-cache_aware}\", \"together\": ${TOGETHER:-4}, \"opening\": ${OPENING:-900}, \"extra\": \"\", \"rep\": \"$rep\""
  grep -qF "$key" "$OUT" && continue
  [ $SECONDS -gt $stop ] && { echo "more to do"; exit; }
  [ "$up" = $mode ] || { $PY real.py stop; $PY real.py start $mode || exit 1; up=$mode; }
  case $name in smg*) export SMG=1;; *) unset SMG;; esac
  NAME=$name REP=$rep $PY affinity.py "${x#*=}" ${PORT:-9000} real $route || { bad=$((bad + 1)); echo "FAILED $name $mode $route $rep"; $PY real.py stop; up=; }      # a crashed server is started again
done; done; done; done; [ ${bad:-0} = 0 ] && echo "all done" || { echo "$bad runs failed"; exit 1; }
