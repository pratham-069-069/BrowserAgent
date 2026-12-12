"""Run the Postman collection with Newman against a fresh local ShopLab (or SHOPLAB_URL).

  python postman/run_newman.py                 # needs Node.js; fetches newman via npx on first use
  SHOPLAB_URL=http://127.0.0.1:8000 python postman/run_newman.py

Writes a JUnit report to reports/newman.xml. Exit code = Newman's.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    npx = shutil.which("npx")
    if not npx:
        print("npx not found: install Node.js 18+ to run Newman")
        return 2
    (ROOT / "reports").mkdir(exist_ok=True)
    with contextlib.ExitStack() as stack:
        url = os.environ.get("SHOPLAB_URL")
        if not url:
            from evals.site import ShopLabServer
            url = stack.enter_context(ShopLabServer(slow_delay_s=0)).base_url
        cmd = [npx, "--yes", "newman@6", "run", str(ROOT / "postman" / "shoplab.postman_collection.json"),
               "-e", str(ROOT / "postman" / "local.postman_environment.json"), "--env-var", f"baseUrl={url}",
               "--reporters", "cli,junit", "--reporter-junit-export", str(ROOT / "reports" / "newman.xml")]
        return subprocess.run(cmd, cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())
