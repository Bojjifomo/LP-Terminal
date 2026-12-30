// A lost open and its replacement on a fake chain: count what really opened, not what was reported.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { executionFailure } from "../safety.mjs";
import * as elysium from "../lib.mjs";
import * as rh from "../rh/lib.mjs";

const OLD = "0x" + "a".repeat(64);
let ME, wallets = 0;                                        // a new one per case: the executor remembers the last nonce per wallet
const root = fs.mkdtempSync(path.join(os.tmpdir(), "previous-"));
test.after(() => fs.rmSync(root, { recursive: true }));

// Blocks take one transaction per nonce. `queue` holds what the trade node knows, `far` what only another node has.
function chain({ mined = 7, far = [], known = [], blind = false }) {
  const done = [], signed = [];
  let count = mined;
  const land = tx => { if (tx.nonce !== count) return false; count++; done.push(tx); return true; };
  const signer = { address: ME, provider: {
    call: async () => "0x", estimateGas: async () => 10n,
    getTransactionCount: async (_, tag) => tag === "latest" ? count : count + known.length,
    getTransaction: async h => known.find(t => t.hash === h) ?? null,
    broadcastTransaction: async raw => {
      const tx = JSON.parse(raw);
      if (blind) throw Error("timeout");
      const rival = known.find(t => t.nonce === tx.nonce);
      if (rival && BigInt(tx.maxFeePerGas) * 10n < rival.maxFeePerGas * 11n) throw Error("replacement transaction underpriced");
      if (rival) known.splice(known.indexOf(rival), 1);
      assert.ok(land(tx), "nonce gap or reuse");
      return { hash: tx.hash, nonce: tx.nonce, wait: async () => ({ hash: tx.hash, status: 1, gasUsed: 1n, logs: [], blockNumber: 1 }) };
    } },
    populateTransaction: async r => ({ ...r, maxFeePerGas: 100n, maxPriorityFeePerGas: 1n }),
    signTransaction: async tx => {
      signed.push(tx);
      tx.hash = null;
      const raw = JSON.stringify({ to: tx.to, nonce: tx.nonce, maxFeePerGas: String(tx.maxFeePerGas) });
      const { ethers } = await import("ethers");
      return ethers.hexlify(ethers.toUtf8Bytes(raw));
    } };
  const send = signer.provider.broadcastTransaction;
  signer.provider.broadcastTransaction = async raw => {
    const { ethers } = await import("ethers");
    return send(JSON.stringify({ ...JSON.parse(ethers.toUtf8String(raw)), hash: ethers.keccak256(raw) }));
  };
  // Later the forgotten one arrives from the other node.
  return { signer, signed, done, late: () => far.concat(known).filter(land).length };
}
function run(name, replace = true) {
  ME = "0x" + String(++wallets).padStart(40, "1");
  const previous = replace && { from: ME, nonce: 7, hashes: [OLD] };
  const file = path.join(root, name.replace(/\W/g, "-"));
  fs.writeFileSync(file, "");
  process.env.LP_EXEC_TRACE = file;
  process.env.LP_PREVIOUS_TX = previous ? JSON.stringify(previous) : "";
  return () => fs.readFileSync(file, "utf8").trim().split("\n").filter(Boolean).map(x => JSON.parse(x));
}
const lost = { hash: OLD, to: "mint", nonce: 7, maxFeePerGas: 200n, maxPriorityFeePerGas: 2n };

for (const [name, { sendTx }] of Object.entries({ elysium, rh })) {
  test(name + ": the lost open cannot land after its replacement", async () => {
    const log = run(name + "far"), c = chain({ far: [lost] });
    await sendTx(c.signer, { to: "mint", data: "0x" });
    assert.equal(c.late(), 0);
    assert.equal(c.done.length, 1);
    assert.deepEqual([log()[0].nonce, log()[0].from], [7, ME]);
  });
  test(name + ": one still queued is replaced with a higher fee, and the next one leaves no gap", async () => {
    run(name + "queued");
    const c = chain({ known: [lost] });
    await sendTx(c.signer, { to: "mint", data: "0x" });
    assert.equal(c.signed[0].nonce, 7);
    assert.ok(c.signed[0].maxFeePerGas >= 220n && c.signed[0].maxPriorityFeePerGas <= c.signed[0].maxFeePerGas);
    await sendTx(c.signer, { to: "second slice", data: "0x" });
    assert.deepEqual(c.done.map(t => t.nonce), [7, 8]);
    assert.equal(c.late(), 0);
  });
  test(name + ": nothing is signed when the lost one landed meanwhile", async () => {
    run(name + "landed");
    const c = chain({ mined: 8 });
    const err = await sendTx(c.signer, { to: "mint", data: "0x" }).then(() => null, e => e);
    assert.equal(c.signed.length, 0);
    const said = executionFailure(err);
    assert.deepEqual([said.sent, said.retryable], [false, true]);
    assert.match(said.error, /Cek Portfolio/);
  });
  test(name + ": without a lost open nothing changes", async () => {
    run(name + "none", false);
    const c = chain({ known: [{ ...lost, to: "other" }] });
    await assert.rejects(sendTx(c.signer, { to: "mint", data: "0x" }), /nonce gap|Submission unknown/);
    assert.equal(c.signed[0].nonce, 8);                      // the usual count, queue included
  });
  test(name + ": an approval says so in the trace", async () => {
    const log = run(name + "approve", false), c = chain({});
    await sendTx(c.signer, { to: "token", data: "0x095ea7b3" + "0".repeat(128) });
    assert.equal(log()[0].approve, true);
  });
}
