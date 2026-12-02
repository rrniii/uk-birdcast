#!/usr/bin/env python3
"""Submit a private, separately identified mixture training workflow on LOTUS."""

import argparse
import json
import shlex
import subprocess
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
for name in ("root", "python", "project-root", "inputs", "build", "output"):
    parser.add_argument("--" + name, type=Path, required=True)
parser.add_argument("--afterok", required=True)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
logs = args.output / "logs"
logs.mkdir(exist_ok=True)
if (args.output / "jobs.json").exists():
    raise SystemExit("Training workflow already submitted; inspect its jobs before retrying")


def submit(name, command, dependency, *, array=None, cpus=1, memory="8G", hours=4):
    shell = "module load jaspy/3.12/v20250704 jasr/4.4/v20250704 && "
    shell += "export PYTHONPATH=" + shlex.quote(str(args.root / "src")) + " && "
    shell += shlex.join([str(arg) for arg in command])
    request = [
        "sbatch",
        "--parsable",
        "--account=ncas_radar",
        "--partition=standard",
        "--qos=" + ("high" if cpus > 1 else "standard"),
        f"--cpus-per-task={cpus}",
        f"--mem={memory}",
        f"--time={hours:02d}:00:00",
        "--job-name=" + name,
        "--output=" + str(logs / (name + "-%A_%a.out")),
        "--error=" + str(logs / (name + "-%A_%a.err")),
        "--dependency=afterok:" + dependency,
        "--wrap=" + shlex.join(["bash", "-lc", shell]),
    ]
    if array:
        request.append("--array=" + array)
    return subprocess.check_output(request, text=True).strip().split(";")[0]


jobs = {}
jobs["prepare"] = submit(
    "mixture_model_prepare",
    [
        args.python,
        "-m",
        "birdcast_uk.mixture_models",
        "prepare",
        "--inputs",
        args.inputs,
        "--build",
        args.build,
        "--project-root",
        args.project_root,
        "--output",
        args.output,
    ],
    args.afterok,
)
plan = args.output / "training-plan.json"
jobs["fit"] = submit(
    "mixture_model_fit",
    [args.python, args.root / "scripts/run_mixture_fit.py", "--plan", plan, "--root", args.root],
    jobs["prepare"],
    array="0-7%2",
    cpus=8,
    memory="32G",
    hours=24,
)
jobs["assemble"] = submit(
    "mixture_model_assemble",
    [
        args.python,
        "-m",
        "birdcast_uk.mixture_models",
        "assemble",
        "--plan",
        plan,
        "--output",
        args.output / "component-selection.json",
    ],
    jobs["fit"],
)
(args.output / "jobs.json").write_text(json.dumps(jobs, indent=2) + "\n")
print(json.dumps(jobs))
