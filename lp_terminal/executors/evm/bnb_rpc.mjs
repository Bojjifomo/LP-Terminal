export const CHAIN_ID = 56;
export const RPCS = [
  (process.env.BNB_RPC_URL || "").trim(),
  "https://bsc-dataseed.bnbchain.org",
  "https://bsc-dataseed1.defibit.io",
  "https://bsc-dataseed1.ninicoin.io",
  "https://bsc-dataseed2.bnbchain.org",
].filter(Boolean);

export const V4_SV = "0xd13dd3d6e93f276fafc9db9e6bb47c1180aee0c4";
