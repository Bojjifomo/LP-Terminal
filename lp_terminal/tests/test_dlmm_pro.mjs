// DLMM Pro simulator maths, offline. Needs `npm install` in dlmm_pro/executor.
import assert from "node:assert/strict";
import { test } from "node:test";
import { units, tickRange, explain } from "../../dlmm_pro/executor/simulate.mjs";

const pct = (tick, from) => (1.0001 ** (tick - from) - 1) * 100;

test("amounts keep every digit and refuse anything but a plain decimal", () => {
  assert.equal(units("0.016575", 9).toString(), "16575000");
  assert.equal(units("123456789.123456789", 6).toString(), "123456789123456");
  for (const bad of ["1e5", "-1", "", "0x10", "1.2.3"]) assert.throws(() => units(bad, 6));
});
test("a normal pool puts every range at or below the current tick", () => {
  for (const current of [-24449, 24485, 0, -1]) for (const spacing of [1, 16, 256]) {
    const a = tickRange({ topPct: 0, bottomPct: 12 }, current, spacing, false), b = tickRange({ topPct: 12, bottomPct: 24 }, current, spacing, false);
    assert.ok(a.tickUpperId <= current && a.tickLowerId < a.tickUpperId);
    assert.equal(b.tickUpperId, a.tickLowerId, "slices touch, no gap and no overlap");
    assert.ok([a, b].every(r => r.tickLowerId % spacing === 0 && r.tickUpperId % spacing === 0));
    assert.ok(Math.abs(pct(a.tickLowerId, current) + 12) < spacing * 0.01 + 0.1);
  }
});
test("an inverted pool puts every range above the current tick", () => {
  for (const current of [-24449, 24485, 256]) {
    const r = tickRange({ topPct: 0, bottomPct: 50 }, current, 256, true);
    assert.ok(r.tickLowerId > current && r.tickUpperId > r.tickLowerId);
    assert.ok(Math.abs(pct(r.tickUpperId, current) - 100) < 6);
  }
});
test("broken ranges are refused", () => {
  for (const [topPct, bottomPct] of [[5, 5], [10, 5], [-1, 5], [0, 100], [0, NaN]]) assert.throws(() => tickRange({ topPct, bottomPct }, 0, 1, false));
});
test("a closed pool, an empty wallet and a program error read differently", () => {
  assert.equal(explain({}, ["Program log: AnchorError. Error Code: InvalidActivationAccess. Error Number: 6000"]).kind, "access");
  assert.equal(explain({}, ["Transfer: insufficient lamports 5, need 10"]).kind, "funds");
  assert.equal(explain("AccountNotFound").kind, "funds");
  assert.equal(explain({ InstructionError: [1, { Custom: 6001 }] }).kind, "program");
});
