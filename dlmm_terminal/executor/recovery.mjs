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

export async function simulateSigned(connection,raw,decode) {
  const tx=decode(raw);
  const result=await connection.simulateTransaction(tx,{sigVerify:true,commitment:"confirmed"});
  if (result?.value?.err!==null) {
    const err=result?.value?.err;
    const stale=err==="BlockhashNotFound";
    throw Object.assign(Error(stale?"Blockhash expired":JSON.stringify(err)||"Simulation unavailable"),
      {simulation:err||true,final:!stale});
  }
}

export async function readReceipt(connection,sig,wait=ms=>new Promise(r=>setTimeout(r,ms))) {
  for (const delay of [0,300,800,1600,3000]) {
    if (delay) await wait(delay);
    try {
      const data=await connection.getTransaction(sig,{commitment:"confirmed",maxSupportedTransactionVersion:0});
      if (data?.meta) return data;
    } catch { /* confirmed but this RPC replica may lag */ }
  }
  throw Object.assign(Error("Receipt unavailable"),{sent:true,signature:sig});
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
