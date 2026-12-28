#!/bin/sh
# Every test, in parts at the same time. Prints only what matters.
cd "$(dirname "$0")/.."
python=.venv/bin/python
[ -x $python ] || { echo "First run: python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements.txt"; exit 1; }
for c in $(grep -oE '^class [A-Za-z]+\((Base|unittest.TestCase)\)' test_app.py | sed -E 's/class ([A-Za-z]+).*/\1/' | grep -v '^Base$'); do
  (out=$($python -m unittest test_app.$c 2>&1); echo "$c: $(echo "$out" | grep -E '^Ran') $(echo "$out" | tail -1)"; echo "$out" | grep -A25 -E '^(FAIL|ERROR):') &
done
(node --test 2>&1 | grep -E "^# (pass|fail)" | tr '\n' ' '; echo) &
# The iPhone and Apple TV app is not public. Where its folder is next to this one, its check runs too.
apps=../wallminder-apps/check/run.sh
[ -x $apps ] && (if out=$($apps . 2>&1); then echo "apps: ok"; else echo "apps: FAILED"; echo "$out" | tail -25; fi) &
wait
