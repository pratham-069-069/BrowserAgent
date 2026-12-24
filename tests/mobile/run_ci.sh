#!/usr/bin/env bash
# Start Appium, wait for it, run the mobile suite. Called by .github/workflows/mobile.yml with an emulator running.
set -uo pipefail
mkdir -p reports
appium --port 4723 --allow-insecure chromedriver_autodownload > reports/mobile-appium.log 2>&1 &
for _ in $(seq 60); do curl -sf http://127.0.0.1:4723/status > /dev/null && break; sleep 1; done
python -m pytest tests/mobile -v -rs --junitxml=reports/mobile.xml | tee reports/mobile.txt
code=$?
# Shown on the run page, readable without downloading logs. A suite that only skipped is not a pass.
summary=$(tail -n 1 reports/mobile.txt)
echo "::notice title=Mobile suite::$summary"
grep -E "^(FAILED|ERROR|E  )" reports/mobile.txt | sort -u | head -n 8 | cut -c1-300 | sed 's/^/::error::/'
grep -q " passed" reports/mobile.txt && ! grep -q " skipped" <<< "$summary" || code=1
exit $code
