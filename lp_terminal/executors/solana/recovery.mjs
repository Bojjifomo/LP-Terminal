// Only a pre-broadcast failure can be rebuilt without a receipt. Never expose raw RPC errors.
export function unsent(error,stage) {
  const msg=String(error?.message || error || "");
  let reason="build_failed", detail="Gagal menyiapkan transaksi";
  if (/insufficient|wallet holds|rent|not enough lamports/i.test(msg)) {
    reason="insufficient_funds"; detail="SOL tidak cukup untuk deposit, rent dan biaya";
  } else if (/active bin|bin crossed|price moved|slippage/i.test(msg)) {
    reason="price_moved"; detail="Harga keluar dari batas. Refresh range";
  } else if (/not found|missing solana position/i.test(msg)) {
    reason="position_missing"; detail="Posisi tidak ditemukan. Refresh portfolio";
  } else if (/blockhash|expired/i.test(msg)) {
    reason="expired"; detail="Blockhash kedaluwarsa sebelum pengiriman";
  } else if (/429|timeout|goaway|fetch failed|ECONNRESET/i.test(msg)) {
    reason="rpc_unavailable"; detail="RPC belum siap";
  } else if (error?.simulation) {
    reason="simulation_failed"; detail="Simulasi ditolak";
    const code=error.simulation?.InstructionError?.[1]?.Custom;
    if (Number.isSafeInteger(code)) detail+=" (program "+code+")";
  }
  return {ok:false,stage,status:reason,sent:false,retryable:true,
    error:detail+". Belum dikirim."};
}

export async function simulateSigned(connection,raw,decode,closed=[]) {
  const tx=decode(raw);
  const opts={sigVerify:true,commitment:"confirmed"};
  if (closed.length) opts.accounts={encoding:"base64",addresses:closed};
  const result=await connection.simulateTransaction(tx,opts);
  if (result?.value?.err!==null) {
    const err=result?.value?.err;
    const stale=err==="BlockhashNotFound";
    throw Object.assign(Error(stale?"Blockhash expired":JSON.stringify(err)||"Simulation unavailable"),
      {simulation:err||true,final:!stale});
  }
  if (closed.length) {
    const accounts=result.value.accounts;
    if (!Array.isArray(accounts) || accounts.length!==closed.length ||
        accounts.some(account=>account!==null && account?.lamports!==0))
      throw Object.assign(Error("Simulation left position open"),{simulation:true,final:true});
  }
}

export async function readReceipt(connection,sig,wait=ms=>new Promise(r=>setTimeout(r,ms))) {
  const config={commitment:"confirmed",maxSupportedTransactionVersion:0};
  const matches=data=>data?.transaction?.signatures?.[0]===sig && data.meta?.err===null;
  for (const delay of [0,300,800,1600,3000,4000]) {
    if (delay) await wait(delay);
    try {
      const data=await connection.getTransaction(sig,config);
      if (matches(data)) return data;
      if (data!=null) break; // mismatched, malformed or reverted
    } catch { /* confirmed but this RPC replica may lag */ }
    if (connection.getParsedTransaction && (delay===300 || delay===3000)) {
      try {
        const parsed=await connection.getParsedTransaction(sig,config);
        if (matches(parsed)) return parsed;
        if (parsed!=null) break;
      } catch { /* keep reading the original signature */ }
    }
  }
  throw Object.assign(Error("Receipt unavailable"),{sent:true,signature:sig});
}

// What became of a signed single-transaction slice whose confirmation never arrived.
// "dropped" needs all of: the finalized chain is past the last block that could include
// it, no status in the signature history, and the position account it creates in the same
// transaction is absent at a finalized slot at or after that point. The key of that
// account is new, so nothing else can create or remove it. Anything less is "unknown".
export async function sliceFate(connection,{sig,lastValidBlockHeight,position,funded},
    {wait=ms=>new Promise(r=>setTimeout(r,ms)),limit=150000,now=Date.now}={}) {
  if (!sig || !Number.isSafeInteger(lastValidBlockHeight) || lastValidBlockHeight<=0 ||
      ["getEpochInfo","getAccountInfoAndContext","getSignatureStatuses"].some(k=>typeof connection[k]!=="function"))
    return {state:"unknown"};
  const read=async promise=>{
    let timer;
    try {
      return await Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error("RPC timeout")),8000);})]);
    } finally { clearTimeout(timer); }
  };
  const until=now()+limit;
  while (now()<until) {
    try {
      // Read the height first, so the later reads describe the chain after expiry.
      const tip=await read(connection.getEpochInfo("finalized"));
      const status=(await read(connection.getSignatureStatuses([sig],{searchTransactionHistory:true})))?.value?.[0];
      if (status?.err===null && ["confirmed","finalized"].includes(status.confirmationStatus)) return {state:"landed"};
      if (status?.err && status.confirmationStatus==="finalized") return {state:"reverted",err:status.err};
      if (status===null && Number.isSafeInteger(tip?.blockHeight) && Number.isSafeInteger(tip?.absoluteSlot) &&
          tip.blockHeight>lastValidBlockHeight+32) {
        const account=await read(connection.getAccountInfoAndContext(position,
          {commitment:"finalized",minContextSlot:tip.absoluteSlot}));
        if (account?.context?.slot>=tip.absoluteSlot) {
          if (account.value===null) return {state:"dropped"};
          if (account.value && await read(funded())) return {state:"landed"};
        }
      }
    } catch { /* a failed read proves nothing: ask again until the limit */ }
    await wait(4000);
  }
  return {state:"unknown"};
}

export function rentFor(slices) {
  return slices.reduce((sum,s)=>sum+41900000n+BigInt(Math.max(0,s.width-70))*600000n,0n);
}

export function reopenBudget(net,balance,slices) {
  // Preserve existing wallet inventory. Reserve the same rent as open_ladder and
  // leave space for fees even if the wallet has no unrelated SOL.
  const funds=net<balance-20000000n?net:balance-20000000n;
  return (funds-rentFor(slices))*999n/1000n;
}

// SDK amounts can be decimal strings, including exponent notation. Floor the
// expected, pre-close estimate. Actual sale size always comes from receipt deltas.
export function rawFloor(value) {
  const match=/^(\d{1,80})(?:\.(\d{1,80}))?(?:e([+-]?\d{1,3}))?$/i.exec(String(value));
  if (!match) throw Error("Invalid token amount");
  const fraction=match[2] || "";
  const shift=Number(match[3] || 0)-fraction.length;
  if (shift>80) throw Error("Invalid token amount");
  const n=BigInt(match[1]+fraction);
  return shift<0 ? n/10n**BigInt(-shift) : n*10n**BigInt(shift);
}

// Only for a newly generated position that must sign a single atomic
// initialize-and-fund transaction. An empty or extended position proves nothing.
export async function fundedPosition(connection,dlmm,position,owner,range) {
  const info=await connection.getAccountInfo(position,"confirmed");
  if (!info?.owner?.equals(dlmm.program.programId) || info.executable!==false) return false;
  const data=dlmm.program.coder.accounts.decode("positionV2",info.data);
  return data.owner.equals(owner) && data.lbPair.equals(dlmm.pubkey) &&
    data.lowerBinId===range.lo && data.upperBinId===range.hi &&
    data.liquidityShares.slice(0,range.width).some(value=>BigInt(value.toString())>0n);
}

// Pack the SDK's standard same-pool SOL withdrawals only. Keep every DLMM
// instruction in order, collapse identical idempotent ATA setup, and unwrap
// the same WSOL account once at the end. Never drop an unfamiliar instruction.
export function packCloses(web3,txs,owner,program) {
  if (txs.length<2 || txs.length>3) return null;
  const {Transaction,ComputeBudgetProgram,PublicKey}=web3;
  const ata="ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL";
  const token="TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA";
  const identity=ix=>JSON.stringify([String(ix.programId),Array.from(ix.data),
    ix.keys.map(k=>[String(k.pubkey),k.isSigner,k.isWritable])]);
  const seen=new Set(), body=[];
  let units=0, unwrap;
  for (const t of txs) {
    const [budget,...ixs]=t.instructions;
    if (!budget || !budget.programId.equals(ComputeBudgetProgram.programId) ||
        budget.data.length!==5 || budget.data[0]!==2) return null;
    units+=Buffer.from(budget.data).readUInt32LE(1);
    const last=ixs.pop();
    if (!last || String(last.programId)!==token || last.data.length!==1 || last.data[0]!==9 ||
        !last.keys[1]?.pubkey.equals(owner) || !last.keys[2]?.pubkey.equals(owner) ||
        (unwrap && identity(unwrap)!==identity(last))) return null;
    unwrap=last;
    if (!ixs.some(ix=>ix.programId.equals(program))) return null;
    for (const ix of ixs) {
      if (ix.programId.equals(program)) body.push(ix);
      else if (String(ix.programId)===ata && ix.data.length===1 && ix.data[0]===1) {
        const key=identity(ix);
        if (!seen.has(key)) body.push(ix);
        seen.add(key);
      } else return null;
    }
  }
  // A placeholder only for sizing. sendOnce replaces it before signing.
  const tx=new Transaction({feePayer:owner,recentBlockhash:PublicKey.default.toBase58()});
  tx.add(ComputeBudgetProgram.setComputeUnitLimit({units:Math.min(1400000,units)}),...body,unwrap);
  try {
    const bytes=tx.serialize({requireAllSignatures:false,verifySignatures:false});
    return bytes.length<=1232 ? tx : null;
  } catch (e) {
    if (/too large|encoding overruns/i.test(e.message)) return null;
    throw e;
  }
}
