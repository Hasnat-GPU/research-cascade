#!/usr/bin/env python3
"""Run the live tool only in the research sandbox with the expected base policy."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import yaml


def main():
    cli = shutil.which("openshell")
    if not cli:
        sys.exit("Install the pinned OpenShell CLI on the controller")
    sandbox = "research-cascade"
    expected = yaml.safe_load(Path(sys.argv[1]).read_text())
    current = subprocess.run(
        [cli, "policy", "get", sandbox, "--base"],
        capture_output=True, check=True, timeout=8,
    )
    if yaml.safe_load(current.stdout) != expected:
        sys.exit("The research sandbox policy differs from the approved policy")
    os.execv(cli, [cli, "sandbox", "exec", "-n", sandbox, "--no-tty", "--",
                   "python3", "-IB", "/repo/openshell_bridge/worker.py", "live"])


if __name__ == "__main__":
    main()
