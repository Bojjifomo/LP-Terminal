// Aerodrome and Velodrome NFTs that are staked in a gauge. The gauge holds the NFT, so the wallet's own NFT list
// does not show it, and it earns the gauge's reward token instead of swap fees.
import * as L from "./lib.mjs";

const { ethers, ZERO } = L;
const TRANSFER = ethers.id("Transfer(address,address,uint256)");
const MC = ["function aggregate3((address target, bool allowFailure, bytes callData)[] calls) view returns ((bool success, bytes returnData)[])"];
const READ = new ethers.Interface(["function allPoolsLength() view returns (uint256)", "function allPools(uint256) view returns (address)", "function gauge() view returns (address)",
  "function nft() view returns (address)", "function stakedValues(address) view returns (uint256[])", "function stakedContains(address,uint256) view returns (bool)",
  "function earned(address,uint256) view returns (uint256)", "function rewardToken() view returns (address)"]);
const ACT = new ethers.Interface(["function withdraw(uint256)", "function getReward(uint256)", "function deposit(uint256)"]);

async function many(provider, calls) {
  const mc = new ethers.Contract(L.MULTICALL3, MC, provider), out = [];
  for (let i = 0; i < calls.length; i += 200)
    out.push(...await mc.aggregate3(calls.slice(i, i + 200).map(([target, name, args = []]) => ({ target, allowFailure: true, callData: READ.encodeFunctionData(name, args) }))));
  return out.map((r, i) => { try { return r.success ? READ.decodeFunctionResult(calls[i][1], r.returnData)[0] : null; } catch { return null; } });
}

// Every NFT the wallet staked: [{ factory, dex, gauge, id }]
export async function stakedOf(owner, provider) {
  const dexs = Object.entries(L.V3_DEXS).filter(([, d]) => d.slipstream);
  const sizes = await many(provider, dexs.map(([f]) => [f, "allPoolsLength"]));
  if (sizes.some(n => n === null)) throw Error("daftar pool gauge");
  const list = dexs.flatMap(([factory, dex], i) => Array.from({ length: Number(sizes[i]) }, (_, k) => ({ factory, dex, k })));
  const pools = await many(provider, list.map(x => [x.factory, "allPools", [x.k]]));
  const gauges = await many(provider, pools.map(p => [p ?? ZERO, "gauge"]));
  const live = list.map((x, i) => ({ ...x, gauge: gauges[i] })).filter(x => x.gauge && x.gauge !== ZERO);
  const ids = await many(provider, live.map(x => [x.gauge, "stakedValues", [owner]]));
  return live.flatMap((x, i) => [...(ids[i] || [])].map(id => ({ factory: x.factory, dex: x.dex, gauge: x.gauge.toLowerCase(), id })));
}

// The gauge that holds this NFT for the wallet, or null. The gauge must be the pool's own.
export async function gaugeHolding(meta, id, holder, owner, provider) {
  if (!meta.dex.slipstream) return null;
  const [gauge, mine] = await many(provider, [[meta.pool, "gauge"], [holder, "stakedContains", [owner, id]]]);
  return gauge && gauge.toLowerCase() === holder.toLowerCase() && mine === true ? holder.toLowerCase() : null;
}

// Tokens that reach the wallet and are not the pool's own two: the gauge's reward.
export function rewardsIn(logs, meta, owner) {
  const who = ethers.zeroPadValue(owner, 32).toLowerCase(), sum = new Map();
  for (const l of logs) if (l.topics.length === 3 && l.topics[0] === TRANSFER && l.topics[2].toLowerCase() === who) {
    const token = l.address.toLowerCase();
    if (token !== meta.token0 && token !== meta.token1) sum.set(token, (sum.get(token) || 0n) + BigInt(l.data));
  }
  return [...sum].map(([token, raw]) => ({ token, raw: String(raw) }));
}

// What the gauge owes for one NFT. Velodrome answers earned(). Aerodrome's gauge on Ink has no public read for it,
// so the node replays the withdrawal without sending it and the reward is read from its logs. null: not readable.
export async function pending(meta, gauge, id, owner, provider) {
  const [earned, token] = await many(provider, [[gauge, "earned", [owner, id]], [gauge, "rewardToken"]]);
  if (earned !== null && token) return earned > 0n ? [{ token: token.toLowerCase(), raw: String(earned) }] : [];
  try {
    const [block] = await provider.send("eth_simulateV1", [{ blockStateCalls: [{ calls: [{ from: owner, to: gauge, data: ACT.encodeFunctionData("withdraw", [id]) }] }] }, "latest"]);
    return block.calls[0].status === "0x1" ? rewardsIn(block.calls[0].logs, meta, owner) : null;
  } catch { return null; }
}

// Takes the NFTs out of the gauge, which pays the reward too. They are back in the wallet afterwards, so a later step
// that fails leaves a normal position that can simply be closed again.
export async function unstake(meta, positions, signer, receipt, progress) {
  const txs = [], rewards = [];
  for (const p of positions.filter(x => x.gauge)) {
    progress(`Keluarin NFT #${p.id} dari gauge ${meta.dex.name}…`);
    const tx = await signer.sendTransaction({ to: p.gauge, data: ACT.encodeFunctionData("withdraw", [p.id]) }), rc = await receipt(tx, "ink");
    txs.push(tx.hash);
    rewards.push(...rewardsIn(rc.logs, meta, signer.address));
  }
  return { txs, rewards };
}

// Reward only, the NFT stays staked. Aerodrome's gauge on Ink pays on withdrawal, so there the NFT goes out and back in.
export async function harvest(meta, positions, signer, receipt, progress) {
  const txs = [], rewards = [], loose = [];
  for (const p of positions.filter(x => x.gauge)) {
    const direct = await signer.provider.call({ from: signer.address, to: p.gauge, data: ACT.encodeFunctionData("getReward", [p.id]) }).then(() => true, () => false);
    if (!direct) {
      const out = await unstake(meta, [p], signer, receipt, progress);
      txs.push(...out.txs); rewards.push(...out.rewards);
      try {
        const npm = new ethers.Contract(meta.dex.npm, ["function approve(address,uint256)"], signer), ok = await npm.approve(p.gauge, p.id);
        await receipt(ok, "ink"); txs.push(ok.hash);
        progress(`Stake lagi NFT #${p.id}…`);
        const back = await signer.sendTransaction({ to: p.gauge, data: ACT.encodeFunctionData("deposit", [p.id]) });
        await receipt(back, "ink"); txs.push(back.hash);
      } catch { loose.push(String(p.id)); }
      continue;
    }
    progress(`Ambil reward NFT #${p.id}…`);
    const tx = await signer.sendTransaction({ to: p.gauge, data: ACT.encodeFunctionData("getReward", [p.id]) }), rc = await receipt(tx, "ink");
    txs.push(tx.hash);
    rewards.push(...rewardsIn(rc.logs, meta, signer.address));
  }
  return { txs, rewards, loose };
}
