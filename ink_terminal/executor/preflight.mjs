// Read-only probe of Ink, or of X Layer with `--chain xlayer`, before the first signature. Reuses the shared snapshot reader, which has no wallet.
import { evmSnapshot } from "../../lp_terminal/executors/preflight.mjs";

const V4_STATE_VIEW = "0x76fd297e2d437cd7f76d50f01afe6160f86e9990";
try {
  if (process.env.LP_OFFLINE === "1") throw Error("Offline");
  const [id, env, node] = process.argv[4] === "xlayer" ? [196, "XLAYER_RPC_URL", "https://rpc.xlayer.tech"] : [57073, "INK_RPC_URL", "https://rpc-gel.inkonchain.com"];
  const url = (process.env[env] || "").trim() || node;
  console.log(JSON.stringify(await evmSnapshot(url, id, V4_STATE_VIEW, process.argv[2])));
} catch (e) {
  console.log(JSON.stringify({ error: e.message === "Invalid pool" ? "invalid_pool" : /429/.test(e.message) ? "429" : "degraded" }));
}
