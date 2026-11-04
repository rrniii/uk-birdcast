import shutil
import subprocess
from pathlib import Path

import pytest


def test_browser_raw_profiles_accept_standard_vpts():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to exercise the raw-VPTS browser reader")
    source = Path(__file__).parents[1] / "src/birdcast_uk/static/crow-radar-detail.js"
    script = r"""
const assert = require('node:assert/strict');
global.HTMLElement = class { attachShadow() { return {}; } };
let Component;
global.customElements = { get() {}, define(name, value) { Component = value; } };
require(process.argv[1]);
const component = new Component();
const base = { datetime: '2026-06-21T22:00:00Z', height: 200, dens: 10,
               eta: 30, ff: 10, sd_vvp: 3, gap: 'false', dbz: -20 };
function profile(fields) {
  const rows = [200,400,600,800,1000].map(height => ({...base, height, ...fields}));
  const result = component.normalise(rows);
  assert.equal(result.profiles.length, 1);
  assert.equal(result.first, Date.parse('2026-06-21T22:00:00Z'));
  return result.profiles[0];
}
const legacy = profile({datetime:'2026-06-21 22:00:00', DBZH:20});
const canonical = profile({dbz_all:20});
assert.deepEqual(canonical, legacy);
assert.ok(Number.isNaN(canonical.metrics.mtr));
assert.equal(canonical.metrics.vid, 10);
assert.deepEqual(profile({datetime:'2026-06-21T23:00:00+01:00', dbz_all:20}), canonical);
const zero = profile({dbz_all:0, DBZH:20, dbz:20});
assert.equal(zero.metrics.mtr, 360);
assert.equal(zero.values[0].dbzh, 0);
const biologicalOnly = profile({dbz:20});
assert.equal(biologicalOnly.metrics.mtr, 360);
assert.ok(Number.isNaN(biologicalOnly.values[0].dbzh));
for (const missing of ['', ' ', 'NaN', 'NA', null, undefined]) {
  const result = profile({dbz_all:missing, dens:missing, eta:missing, ff:missing});
  assert.ok(Number.isNaN(result.values[0].dbzh));
  assert.ok(Number.isNaN(result.values[0].dens));
  assert.ok(Number.isNaN(result.values[0].eta));
  assert.ok(Number.isNaN(result.values[0].ff));
}
assert.equal(profile({dbz_all:'', DBZH:0, dbz:20}).values[0].dbzh, 0);
"""
    subprocess.run([node, "-e", script, str(source)], check=True, capture_output=True, text=True)
