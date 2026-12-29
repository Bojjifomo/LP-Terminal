// Offline test for HTTP/2 GOAWAY / UND_ERR_INFO retry in rpc.mjs
// Run: node lp_terminal/executors/solana/tests/test_rpc.mjs
import assert from "node:assert/strict";
import http from "node:http";
import { isTransientFetchError, resilientFetch, timedRead } from "../rpc.mjs";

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

// 5) A read whose answer never comes, or stops halfway, is asked again on a new connection within its limit
const lines = [];
let asked = 0;
const server = http.createServer((req, res) => {
  lines.push(req.socket.remotePort);
  asked++;
  if (asked === 2) return;                                    // silent: the line is open, nothing comes
  if (asked === 3) { res.writeHead(200, { "content-length": "100" }); res.write("{"); return; }
  if (asked === 6) { res.writeHead(503); return res.end(); }
  res.end('{"result":1}');
});
await new Promise(done => server.listen(0, "127.0.0.1", done));
const url = `http://127.0.0.1:${server.address().port}`;
const read = opts => timedRead(url, { method: "POST", body: "{}" }, 300, { sleepFn: async () => {}, ...opts });
assert.deepEqual(await (await read()).json(), { result: 1 });
const began = Date.now();
assert.deepEqual(await (await read()).json(), { result: 1 });  // 2 silent, 3 stops halfway, 4 answers
assert.ok(Date.now() - began < 2000);
assert.equal(new Set(lines.slice(1, 4)).size, 3, "each try has its own connection");
assert.equal((await read()).status, 200);                     // 5
assert.equal((await read()).status, 200);                     // 6 is a 503, 7 answers

// 6) It gives up after three tries with a word unsent() knows, and never retries a refusal of its own caller
asked = 1;
await assert.rejects(timedRead(url, { method: "POST" }, 60, { sleepFn: async () => { asked = 1; } }), /RPC timeout/);
let once = 0;
await assert.rejects(timedRead(url, {}, 300, { fetchImpl: async () => { once++; throw Error("bad params"); } }), /bad params/);
assert.equal(once, 1);
server.closeAllConnections();
server.close();

console.log("test_rpc.mjs: ALL PASSED");
