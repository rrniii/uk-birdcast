#!/usr/bin/env python3
"""Submit verified private observation, prediction, and evaluation staging."""

import argparse
import json
import shlex
import subprocess
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
for name in ("root", "python", "project-root", "inputs", "build", "models", "output"):
    parser.add_argument("--" + name, required=True, type=Path)
parser.add_argument("--archive-job", required=True)
parser.add_argument("--models-job", required=True)
args = parser.parse_args()
logs = args.output / "logs"
logs.mkdir(parents=True, exist_ok=True)
if (args.output / "jobs.json").exists():
    raise SystemExit("Delivery already submitted; inspect recorded jobs")


def submit(name, module, command, dependency, *, array=None, memory="16G", hours=12):
    shell = "module load jaspy/3.12/v20250704 jasr/4.4/v20250704 && "
    shell += "export PYTHONPATH=" + shlex.quote(str(args.root / "src")) + " && "
    shell += shlex.join([str(arg) for arg in [args.python, "-m", module, *command]])
    request = [
        "sbatch",
        "--parsable",
        "--account=ncas_radar",
        "--partition=standard",
        "--qos=standard",
        "--cpus-per-task=1",
        "--mem=" + memory,
        f"--time={hours}:00:00",
        "--job-name=" + name,
        "--output=" + str(logs / (name + "-%A_%a.out")),
        "--error=" + str(logs / (name + "-%A_%a.err")),
        "--dependency=afterok:" + dependency,
        "--wrap=" + shlex.join(["bash", "-lc", shell]),
    ]
    if array:
        request.append("--array=" + array)
    job = subprocess.check_output(request, text=True).strip().split(";")[0]
    jobs[name] = job
    (args.output / "jobs.json").write_text(json.dumps(jobs, indent=2) + "\n")
    return job


jobs = {}
delivery = "birdcast_uk.mixture_delivery"
evaluation = "birdcast_uk.mixture_evaluation"
component = args.models / "component-selection.json"
prediction_root = args.output / "model"
plan = prediction_root / "prediction-plan.json"
later = args.output / "evaluation"
predict_script = args.root / "scripts/predict_gamm_components.R"
submit(
    "mixture_observations",
    delivery,
    [
        "observations",
        "--inputs",
        args.inputs,
        "--build",
        args.build,
        "--output",
        args.output / "observations",
        "--radars",
        args.project_root / "data/radars.json",
    ],
    args.archive_job,
)
prepared = submit(
    "mixture_prediction_prepare",
    delivery,
    [
        "prepare-predictions",
        "--component",
        component,
        "--grids",
        args.project_root / "artifacts/gamm-experiments/selected_uk_holdout_v3/era5-grid",
        "--output",
        prediction_root,
    ],
    args.models_job,
)
predicted = submit(
    "mixture_predictions",
    delivery,
    [
        "predict-day",
        "--plan",
        plan,
        "--output",
        prediction_root / "predictions",
        "--script",
        predict_script,
    ],
    prepared,
    array="0-364%4",
    memory="8G",
    hours=4,
)
prepared_later = submit(
    "mixture_evaluation_prepare",
    evaluation,
    [
        "prepare",
        "--inputs",
        args.inputs,
        "--build",
        args.build,
        "--weather",
        args.project_root / "data/model-cycle/site-features",
        "--output",
        later,
    ],
    args.archive_job,
)
evaluated = submit(
    "mixture_evaluation",
    evaluation,
    [
        "run",
        "--original",
        args.project_root
        / "data/reanalysis/model-authority/fabfeceba85ed637b8eddd7909199e22913b251a901f5f452c8011a35e9ac3ea/component-selection.json",
        "--mixture",
        component,
        "--project-root",
        args.project_root,
        "--script",
        predict_script,
        "--output",
        later,
    ],
    prepared_later + ":" + args.models_job,
)
submit(
    "mixture_model_release",
    delivery,
    [
        "models",
        "--plan",
        plan,
        "--predictions",
        prediction_root / "predictions",
        "--component",
        component,
        "--evaluation",
        later / "evaluation.json",
        "--output",
        prediction_root,
    ],
    predicted + ":" + evaluated,
)
print(json.dumps(jobs))
