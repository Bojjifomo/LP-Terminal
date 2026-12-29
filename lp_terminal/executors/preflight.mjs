// Read-only by construction. No wallet, signer, transaction methods or RPC fallback.
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

// Why a read failed, in a fixed word. Never the message itself: it can hold the RPC address with its key.
const failed=(message,detail)=>Object.assign(Error(message),{detail});

async function checkedFetch(url, init) {
  const response = await fetch(url, {...init, redirect:"error", signal:AbortSignal.timeout(5000)});
  if (response.status===429) throw Error("429");
  if (!response.ok) throw failed("RPC unavailable",[401,402,403].includes(response.status)?"auth":"server");
  return response;
}

/** A dropped connection or a short 5xx gets one more try. A refusal, a rate limit or a timeout does not. */
export function retryOnce(transport=checkedFetch,wait=250) {
  let detail;
  const read=async (url,init)=>{
    for (let last=false;;last=true) {
      try { return await transport(url,init); }
      catch (e) {
        detail=e.detail||(e.name==="TimeoutError"?"timeout":e.message==="429"?undefined:"network");
        if (last || !["server","network"].includes(detail)) throw e;
        await new Promise(done=>setTimeout(done,wait));
      }
    }
  };
  // web3.js wraps errors in its own, so the reason is kept here.
  return {read,why:()=>detail};
}

export async function evmSnapshot(url, chainId, stateView, pool, transport=checkedFetch) {
  const v4 = /^0x[\da-f]{64}$/i.test(pool);
  if (!v4 && !/^0x[\da-f]{40}$/i.test(pool)) throw Error("Invalid pool");
  async function read(method, params) {
    const response = await transport(url, {method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({jsonrpc:"2.0",id:1,method,params})});
    const data=await response.json();
    if (method==="eth_call" && data.id===1 && (data.error?.code===3 || data.result==="0x"))
      throw Error("Invalid pool");
    if (data.error || data.id!==1 || data.result==null)
      throw Error(Number(data.error?.code)===429 ? "429" : "Invalid RPC reply");
    return data.result;
  }
  if (BigInt(await read("eth_chainId",[]))!==BigInt(chainId)) throw Error("Wrong network");
  const block=await read("eth_getBlockByNumber",["latest",false]);
  if (!/^0x[\da-f]+$/i.test(block.number)) throw Error("Missing block");
  const call=v4 ? {to:stateView,data:"0xc815641c"+pool.slice(2)} : {to:pool,data:"0x3850c7bd"};
  const slot=await read("eth_call",[call,block.number]);
  if (!/^0x(?:[\da-f]{64}){4,}$/i.test(slot)) throw Error("Invalid slot");
  const price=BigInt(slot.slice(0,66));
  const tick=BigInt.asIntN(256,BigInt("0x"+slot.slice(66,130)));
  if (price<=0n || price>=1n<<160n || tick < -887272n || tick>887272n) throw Error("Invalid price");
  return {timestamp:Number(block.timestamp),tick:Number(tick)};
}

const CLOCK="SysvarC1ock11111111111111111111111111111111";
/** The newest slot may have no block time yet. The chain's own clock holds the same time for it. */
async function chainTime(connection,slot,clock) {
  const time=await connection.getBlockTime(slot).catch(e=>{ if(!clock || /429/.test(e.message)) throw e; return null; });
  if (Number.isSafeInteger(time) || !clock) return time;
  const account=await connection.getAccountInfo(clock,"confirmed");
  if (!(account?.data?.length>=40)) throw failed("Missing chain time","time");
  return Number(Buffer.from(account.data).readBigInt64LE(32));
}

export async function solanaSnapshot(connection,createPair,clock) {
  const slot=await connection.getSlot("confirmed");
  const [timestamp,pair]=await Promise.all([chainTime(connection,slot,clock),createPair()]);
  const active=await pair.getActiveBin();
  if (!Number.isSafeInteger(active.binId) || !(pair.lbPair.binStep>0)) throw Error("Invalid bin");
  return {timestamp,activeBin:active.binId};
}

async function snapshot(chain,pool) {
  if (process.env.LP_OFFLINE==="1") throw Error("Offline");
  if (chain==="solana") {
    const require=createRequire(new URL("../../dlmm_terminal/executor/rpc.mjs",import.meta.url));
    const {Connection,PublicKey}=require("@solana/web3.js");
    const sdk=require("@meteora-ag/dlmm");
    const {keyedUrl,PUBLIC_RPC}=await import("../../dlmm_terminal/executor/rpc.mjs");
    const {read,why}=retryOnce();
    const connection=new Connection(keyedUrl()||PUBLIC_RPC,{
      commitment:"confirmed",disableRetryOnRateLimit:true,fetch:read
    });
    try {
      return await solanaSnapshot(connection, ()=>(sdk.default??sdk).create(connection,new PublicKey(pool)),new PublicKey(CLOCK));
    } catch (e) { throw Object.assign(e,{detail:e.detail||why()}); }
  }
  if (chain==="bnb") {
    const {RPCS,CHAIN_ID,V4_SV}=await import("./evm/bnb_rpc.mjs");
    return evmSnapshot(RPCS[0],CHAIN_ID,V4_SV,pool);
  }
  if (!["elysium","rh"].includes(chain)) throw Error("Invalid network");
  const lib=chain==="rh" ? await import("../../rh_terminal/executor/lib.mjs")
                          : await import("../../elysium_terminal/executor/lib.mjs");
  return evmSnapshot(lib.tradeUrl(),lib.CHAIN_ID,lib.STATE_VIEW,pool);
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  try {
    const result=await snapshot(process.argv[2],process.argv[3]);
    console.log(JSON.stringify(result));
  } catch (e) {
    const error=e.message==="Invalid pool"?"invalid_pool":/429/.test(e.message)?"429":"degraded";
    console.log(JSON.stringify({error,...(error==="degraded" && e.detail ? {detail:e.detail} : {})}));
  }
}
