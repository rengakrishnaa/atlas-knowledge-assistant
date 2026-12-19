"""Run from the project root with Docker Desktop and Python 3.12."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from dataset import ROOT

parser = argparse.ArgumentParser()
parser.add_argument("--send-synthetic-evidence", action="store_true", required=True)
parser.add_argument(
    "--resume",
    action="store_true",
    help="Reuse checkpoints only for the same dataset, code and models.",
)
args = parser.parse_args()
os.chdir(ROOT.parent)
out = Path(".data/benchmark").resolve()
out.mkdir(parents=True, exist_ok=True)
if any(out.iterdir()) and not args.resume:
    parser.error("Archive .data/benchmark for a new run or use --resume after an interruption.")


def run(*command):
    subprocess.run(command, check=True)


run(sys.executable, "benchmark/dataset.py")
run("docker", "compose", "build", "app", "judge")
run("docker", "compose", "build", "benchmark")
compose = ["docker", "compose", "run", "--rm", "--no-deps"]
run(
    *compose,
    "-e",
    "DATABASE_URL=sqlite:////tmp/bench.db",
    "-e",
    "DATA_DIR=/tmp",
    "-e",
    "PYTHONPATH=/srv",
    "-e",
    "MODELS=true",
    "-e",
    "DEMO=false",
    "-v",
    f"{ROOT}:/bench:ro",
    "-v",
    f"{out}:/results",
    "app",
    "python",
    "-u",
    "/bench/collect.py",
)
run(*compose, "benchmark")
run(sys.executable, "benchmark/publish.py")
