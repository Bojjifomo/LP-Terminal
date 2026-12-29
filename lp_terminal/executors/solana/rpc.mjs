// One place that decides which RPC a script talks to, and counts every request, so the
// Helius free tier is only spent where it has to be.
//
//   readConnection()   read-only work (ladder plan / preview): public node first, keyed RPC
//                      (SOLANA_RPC_URL, e.g. Helius) only if the public one fails.
//   tradeConnection()  build, simulate, send, confirm: the keyed RPC (public if none is set).
//   rpcStats()         {calls, byHost: {host: n}, byMethod: {method: n}} for the JSON output;
//                      Python logs it to data/rpc_usage.jsonl (`python -m dlmm_terminal rpc`).
import { AsyncLocalStorage } from "node:async_hooks";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
let _Connection = null;
const getConnectionCtor = () => (_Connection ||= require("@solana/web3.js").Connection);

// Node 26 talks HTTP/2: every request shares one connection. When that line goes silent, all of them
// wait on it, and so does a retry. HTTP/1.1 closes the line of a request that ran out of time, and a
// retry gets a connection pool of its own. The Agent is the one inside Node; undici is not installed.
let line = null;
function freshLine() {
  const now = [2, 1].map(n => globalThis[Symbol.for(`undici.globalDispatcher.${n}`)]).find(Boolean);
  try { return now ? new now.constructor({ allowH2: false }) : undefined; } catch { return undefined; }
}
async function http1Fetch(input, init, attempt = 0) {
  if (!line) { try { await fetch("data:,"); } catch {} line = freshLine(); }   // the first fetch creates Node's own agent
  const own = attempt ? freshLine() : undefined;
  const dispatcher = own ?? line;
  try { return await fetch(input, dispatcher ? { ...init, dispatcher } : init); }
  finally { own?.close?.().catch(() => {}); }                 // lets the running answer finish, then lets go
}

// Reads that had no time limit at all. One lost answer held a re-entry for a minute, until its price
// was too old. A read changes nothing, so a silent one is asked again. Everything else keeps its own limit.
const READ_MS = { getMultipleAccounts: 4000, getLatestBlockhash: 4000, getBalance: 4000, getTokenAccountsByOwner: 5000,
  simulateTransaction: 6000, getProgramAccounts: 10000 };
export async function timedRead(input, init, ms, { tries = 3, fetchImpl = http1Fetch, sleepFn = sleep } = {}) {
  for (let attempt = 0; ; attempt++) {
    const limit = AbortSignal.timeout(ms);
    try {
      const res = await fetchImpl(input, { ...init, signal: init?.signal ? AbortSignal.any([limit, init.signal]) : limit }, attempt);
      if (attempt + 1 < tries && [429, 502, 503, 504].includes(res.status)) {
        try { await res.body?.cancel?.(); } catch {}
      } else {                                                // the body can stall too, so it is read inside the limit
        return new Response(await res.arrayBuffer(), { status: res.status, statusText: res.statusText, headers: { "content-type": "application/json" } });
      }
    } catch (err) {
      if (init?.signal?.aborted || !(limit.aborted || isTransientFetchError(err))) throw err;
      if (attempt + 1 >= tries) throw limit.aborted ? Error("RPC timeout") : err;
    }
    await sleepFn(250 * (2 ** attempt));
  }
}

export const PUBLIC_RPC = "https://api.mainnet-beta.solana.com";
const stats = { calls: 0, byHost: {}, byMethod: {} };
const sleep = ms => new Promise(r => setTimeout(r, ms));

const TRANSIENT_CODES = new Set([
  "UND_ERR_INFO",
  "UND_ERR_SOCKET",
  "UND_ERR_CLOSED",
  "UND_ERR_CONNECT_TIMEOUT",
  "UND_ERR_HEADERS_TIMEOUT",
  "UND_ERR_BODY_TIMEOUT",
  "ECONNRESET",
  "ETIMEDOUT",
  "EPIPE",
  "EAI_AGAIN",
]);

export function isTransientFetchError(err) {
  if (!err) return false;
  const code = String(err.code || err.cause?.code || "");
  if (TRANSIENT_CODES.has(code)) return true;
  const msg = `${err.message || ""} ${err.cause?.message || ""}`;
  return /GOAWAY|fetch failed|other side closed|socket hang up|ECONNRESET|ETIMEDOUT|UND_ERR_/i.test(msg);
}

export async function resilientFetch(input, init, { maxTries = 4, fetchImpl = http1Fetch, sleepFn = sleep } = {}) {
  let lastErr;
  for (let attempt = 0; attempt < maxTries; attempt++) {
    try {
      let reqInit = init;
      if (attempt > 0) {
        const hdrs = new Headers(init?.headers || {});
        hdrs.set("connection", "close");
        reqInit = { ...(init || {}), headers: hdrs };
      }
      const res = await fetchImpl(input, reqInit, attempt);
      if (attempt + 1 < maxTries && (res.status === 429 || res.status === 502 || res.status === 503 || res.status === 504 || (res.status >= 520 && res.status <= 524))) {
        try { await res.body?.cancel?.(); } catch {}
        await sleepFn(250 * (2 ** attempt));
        continue;
      }
      return res;
    } catch (err) {
      lastErr = err;
      if (attempt + 1 >= maxTries || !isTransientFetchError(err)) throw err;
      await sleepFn(250 * (2 ** attempt));
    }
  }
  throw lastErr;
}

const label = url => {
  try {
    const h = new URL(url).hostname;
    return /helius/i.test(h) ? "helius" : h === new URL(PUBLIC_RPC).hostname ? "public" : h;
  } catch { return "?"; }
};

// web3.js turns a JSON-RPC preflight failure into a generic SendTransactionError.
// Keep only a matched, first-attempt refusal. A refusal after a network retry
// cannot establish that the earlier request did not land.
const submission = new AsyncLocalStorage();
export async function trackedSend(send) {
  const evidence={attempts:0};
  try { return await submission.run(evidence,send); }
  catch (error) {
    if (evidence.attempts===1 && evidence.rejection)
      throw Object.assign(Error("Preflight rejected"),{rejection:evidence.rejection});
    throw error;
  }
}

export function countingFetch(url, fetchImpl=http1Fetch) {
  const host = label(url);
  return (input, init) => {
    let methods = [];
    try {
      const body = JSON.parse(init?.body ?? "null");
      methods = (Array.isArray(body) ? body : [body]).map(b => b?.method).filter(Boolean);
    } catch {}
    for (const m of methods.length ? methods : ["?"]) {
      stats.calls++;
      stats.byHost[host] = (stats.byHost[host] || 0) + 1;
      stats.byMethod[m] = (stats.byMethod[m] || 0) + 1;
    }
    if (methods.length===1 && READ_MS[methods[0]]) return timedRead(input,init,READ_MS[methods[0]],{fetchImpl});
    // A stalled HTTP response must not consume the entire confirmation window.
    // Give transport retries one shared deadline. Never cancel a caller's signal.
    if (methods.length===1 && ["sendTransaction","getSignatureStatuses","getTransaction","getAccountInfo","getBlockHeight"].includes(methods[0])) {
      const timeout=AbortSignal.timeout(methods[0]==="sendTransaction" ? 8000 : 5000);
      init={...init,signal:init.signal ? AbortSignal.any([timeout,init.signal]) : timeout};
    }
    const context=submission.getStore();
    if (!context || methods.length!==1 || methods[0]!=="sendTransaction")
      return resilientFetch(input,init,{fetchImpl});
    const request=JSON.parse(init.body);
    return resilientFetch(input,init,{fetchImpl:async (target,options,attempt)=>{
      context.attempts++;
      const response=await fetchImpl(target,options,attempt);
      if (context.attempts===1 && response.ok) {
        try {
          const reply=await response.clone().json();
          const err=reply.error?.data?.err;
          const refused=Array.isArray(err?.InstructionError) ||
            ["BlockhashNotFound","InsufficientFundsForFee","AccountNotFound"].includes(err);
          if (request.id!=null && reply.jsonrpc==="2.0" && reply.id===request.id &&
              !("result" in reply) && reply.error?.code===-32002 && refused)
            context.rejection=err;
        } catch {} // Malformed replies remain ambiguous.
      }
      return response;
    }});
  };
}

const make = url => new (getConnectionCtor())(url, { commitment: "confirmed", fetch: countingFetch(url) });

export const keyedUrl = () => process.env.SOLANA_RPC_URL || null;
export const tradeConnection = () => make(keyedUrl() || PUBLIC_RPC);

// Run `fn(connection)` on the public node; on failure (rate limit, timeout) retry once on the keyed RPC.
export async function withReadConnection(fn) {
  try {
    return await fn(make(PUBLIC_RPC));
  } catch (e) {
    if (!keyedUrl()) throw e;
    return await fn(make(keyedUrl()));
  }
}

export const rpcStats = () => stats;
export const connectionFor = url => make(url);
