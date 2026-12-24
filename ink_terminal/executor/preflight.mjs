// Read-only Ink probe before the first signature. Reuses the shared snapshot reader, which has no wallet.
import { evmSnapshot } from "../../lp_terminal/executors/preflight.mjs";

const V4_STATE_VIEW = "0x76fd297e2d437cd7f76d50f01afe6160f86e9990";
try {
  if (process.env.LP_OFFLINE === "1") throw Error("Offline");
  const url = (process.env.INK_RPC_URL || "").trim() || "https://rpc-gel.inkonchain.com";
  console.log(JSON.stringify(await evmSnapshot(url, 57073, V4_STATE_VIEW, process.argv[2])));
} catch (e) {
  console.log(JSON.stringify({ error: e.message === "Invalid pool" ? "invalid_pool" : /429/.test(e.message) ? "429" : "degraded" }));
}
