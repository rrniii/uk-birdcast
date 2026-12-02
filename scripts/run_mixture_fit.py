#!/usr/bin/env python3
"""Fit exactly one frozen mixture component, preserving the Original models."""

import argparse
import json
import os
import subprocess
from pathlib import Path

from birdcast_uk.mixture_archive import sha256

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--plan", type=Path, required=True)
parser.add_argument("--root", type=Path, required=True)
args = parser.parse_args()
plan = json.loads(args.plan.read_text())
entry = plan["components"][int(os.environ["SLURM_ARRAY_TASK_ID"])]
spec = Path(entry["spec"])
if sha256(spec) != entry["spec_sha256"]:
    raise SystemExit("Training specification changed after submission")
output = Path(entry["output"])
if output.exists() and any(output.iterdir()):
    raise SystemExit("Existing model result must be inspected and archived before retry")
subprocess.run(
    ["Rscript", str(args.root / "scripts/fit_gamm.R"), str(spec), str(output)], check=True
)
print(json.dumps({"state": "fitted", "pulse": entry["pulse"], "target": entry["target"]}))
