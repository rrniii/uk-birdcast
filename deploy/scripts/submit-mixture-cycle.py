#!/usr/bin/env python3
"""Schedule a separate mixture update behind the existing ERA5 wind verification."""

import argparse
import fcntl
import json
import os
import re
import shlex
import subprocess
from datetime import datetime, timezone
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
for name in (
    "root",
    "python",
    "project-root",
    "pipeline",
    "wind-root",
    "state",
    "component",
    "s3cmd-config",
):
    parser.add_argument("--" + name, type=Path, required=True)
args = parser.parse_args()

args.state.parent.mkdir(parents=True, exist_ok=True)
with args.state.with_name("submission.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    # Activation has a concrete prerequisite: both initial products were GET/hash verified.
    state = json.loads(args.state.read_text())
    if state.get("state") != "public_verified" or not state.get("models_verified"):
        raise SystemExit(
            "Initial observations and models must be publicly verified before activation"
        )
    active = subprocess.check_output(
        ["squeue", "-u", os.environ["USER"], "-h", "-o", "%j"], text=True
    ).splitlines()
    if any(name.startswith("mixture_daily_") for name in active):
        print(json.dumps({"state": "already_running"}))
        raise SystemExit(0)
    candidates = sorted(
        path
        for path in args.wind_root.glob("logs/*/jobs.json")
        if re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", path.parent.name)
        and path.with_name("manifest.json").is_file()
    )
    if not candidates:
        raise SystemExit("No recorded ERA5 wind job chain")
    wind_jobs = candidates[-1]
    verify = str(json.loads(wind_jobs.read_text())["verify"])
    if not verify.isdigit():
        raise ValueError("invalid ERA5 verification job ID")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    logs = args.state.parent / "logs" / stamp
    logs.mkdir(parents=True)

    def submit(name, module, command, dependency):
        shell = "module load jaspy/3.12/v20250704 jasr/4.4/v20250704 && "
        shell += "export PYTHONPATH=" + shlex.quote(str(args.root / "src")) + " && "
        shell += shlex.join([str(value) for value in [args.python, "-m", module, *command]])
        return (
            subprocess.check_output(
                [
                    "sbatch",
                    "--parsable",
                    "--account=ncas_radar",
                    "--partition=standard",
                    "--qos=high",
                    "--cpus-per-task=8",
                    "--mem=32G",
                    "--time=24:00:00",
                    "--job-name=" + name,
                    "--dependency=afterok:" + dependency,
                    "--output=" + str(logs / (name + "-%j.out")),
                    "--error=" + str(logs / (name + "-%j.err")),
                    "--wrap=" + shlex.join(["bash", "-lc", shell]),
                ],
                text=True,
            )
            .strip()
            .split(";")[0]
        )

    base = "https://ncas-radar-o.s3-ext.jc.rl.ac.uk/uk-wsr-visualizer-public"
    observation_job = submit(
        "mixture_daily_observations",
        "birdcast_uk.mixture_refresh",
        [
            "--state",
            args.state,
            "--wind-manifest",
            wind_jobs.with_name("manifest.json"),
            "--pipeline",
            args.pipeline,
            "--radars",
            args.project_root / "data/radars.json",
            "--s3cmd-config",
            args.s3cmd_config,
            "--base",
            base + "/birdcast-uk",
            "--bucket",
            "uk-wsr-visualizer-public",
        ],
        verify,
    )
    model_job = submit(
        "mixture_daily_models",
        "birdcast_uk.mixture_model_cycle",
        [
            "--state-root",
            args.state.parent / "models",
            "--original-state",
            args.project_root / "data/model-cycle",
            "--component",
            args.component,
            "--script",
            args.root / "scripts/predict_gamm_components.R",
            "--s3cmd-config",
            args.s3cmd_config,
            "--base",
            base,
            "--max-days",
            "90",
        ],
        observation_job,
    )
    jobs = {
        "wind_manifest": str(wind_jobs.with_name("manifest.json")),
        "wind_verify": verify,
        "observations": observation_job,
        "models": model_job,
    }
    (logs / "jobs.json").write_text(json.dumps(jobs, indent=2) + "\n")
    print(json.dumps(jobs))
