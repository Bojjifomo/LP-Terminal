// Offline test for HTTP/2 GOAWAY / UND_ERR_INFO retry in rpc.mjs
// Run: node lp_terminal/executors/solana/tests/test_rpc.mjs
import assert from "node:assert/strict";
import { isTransientFetchError, resilientFetch } from "../rpc.mjs";

// 1) Exact error shape seen on Node.js v26.13.0 (HTTP/2 GOAWAY code 0 / UND_ERR_INFO)
const goawayCause = Object.assign(new Error('HTTP/2: "GOAWAY" frame received with code 0'), { code: "UND_ERR_INFO" });
const goawayErr = Object.assign(new TypeError("fetch failed"), { cause: goawayCause });
assert.equal(isTransientFetchError(goawayErr), true);

// Non-transient error must NOT be retried
assert.equal(isTransientFetchError(new Error("insufficient funds")), false);

// 2) resilientFetch retries GOAWAY twice and succeeds on attempt 3 with connection: close header
let calls = 0;
const seenHeaders = [];
const sleeps = [];
const res = await resilientFetch("https://mainnet.helius-rpc.com", { method: "POST", body: "{}" }, {
  maxTries: 4,
  sleepFn: async ms => { sleeps.push(ms); },
  fetchImpl: async (url, init) => {
    calls++;
    seenHeaders.push(init?.headers instanceof Headers ? init.headers.get("connection") : null);
    if (calls < 3) throw goawayErr;
    return { status: 200, ok: true, json: async () => ({ result: "ok" }) };
  },
});
assert.equal(res.status, 200);
assert.equal(calls, 3);
assert.deepEqual(sleeps, [250, 500]);
assert.deepEqual(seenHeaders, [null, "close", "close"]);

// 3) Gateway 502/503 is retried cleanly
let gwCalls = 0;
const gwRes = await resilientFetch("https://mainnet.helius-rpc.com", { method: "POST" }, {
  maxTries: 3,
  sleepFn: async () => {},
  fetchImpl: async () => {
    gwCalls++;
    return gwCalls === 1 ? { status: 503, ok: false } : { status: 200, ok: true };
  },
});
assert.equal(gwRes.status, 200);
assert.equal(gwCalls, 2);

// 4) Non-transient error fails immediately on attempt 1
let nonTransCalls = 0;
await assert.rejects(
  resilientFetch("https://mainnet.helius-rpc.com", {}, {
    maxTries: 4,
    sleepFn: async () => {},
    fetchImpl: async () => { nonTransCalls++; throw new Error("bad JSON-RPC params"); },
  }),
  /bad JSON-RPC params/
);
assert.equal(nonTransCalls, 1);

console.log("test_rpc.mjs: ALL PASSED");
