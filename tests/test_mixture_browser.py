import shutil
import subprocess
from pathlib import Path

import pytest


def test_dataset_switching_preserves_date_and_rejects_stale_responses():
    node = shutil.which("node")
    if not node:
        pytest.skip("node unavailable")
    script = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
let source = fs.readFileSync(process.argv[1], 'utf8');
source = source.slice(0, source.indexOf('(async function initialise()')) + source.slice(source.indexOf('async function fetchJson'));
const elements = new Map();
const context = {console, URL, URLSearchParams, Date, Path2D: class {},
  document: {getElementById(id) {if (!elements.has(id)) elements.set(id, {}); return elements.get(id);}}};
vm.createContext(context); vm.runInContext(source, context);
vm.runInContext(`
state.date = '2026-11-29'; state.dates.observed = state.date;
state.historical = {first_date:'2014-01-01',latest_date:'2026-11-23'};
const originalRequest = loadRequest(); const originalKey = modelDayKey();
state.dataset = 'mixture-default';
if (loadIsCurrent(originalRequest)) throw Error('accepted stale original response');
if (modelDayKey() === originalKey) throw Error('cross-dataset cache collision');
setRangeForView();
if (state.date !== '2026-11-29') throw Error('silently changed date');
const totals = aggregateObservedRows([
 {radar:'test',profiles:1,vid:0,mixture_corrected:2,mixture_retained_uncorrected:1,mixture_missing:3},
 {radar:'test',profiles:1,vid:null,mixture_corrected:1,mixture_retained_uncorrected:2,mixture_missing:1}]);
if (totals[0].vid !== 0 || totals[0].mixture_corrected !== 3 || totals[0].mixture_missing !== 4) throw Error('coverage/zero aggregation');
state.visibleRows = totals; renderDatasetStatus();
state.view = 'modelled'; state.model = null; renderDatasetStatus();
`, context);
assert.match(elements.get('datasetStatus').textContent, /not yet published/);
"""
    source = Path(__file__).parents[1] / "src/birdcast_uk/static/app.js"
    subprocess.run([node, "-e", script, str(source)], check=True, capture_output=True, text=True)
