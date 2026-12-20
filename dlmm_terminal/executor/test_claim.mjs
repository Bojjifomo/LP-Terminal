// Run after installing the pinned executor dependencies. Real Meteora fee
// checks and web3.js transaction encoding, local transport and generated keys.
import test from "node:test";
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {mkdtempSync,writeFileSync,copyFileSync,rmSync,mkdirSync} from "node:fs";
import {join} from "node:path";
import {tmpdir} from "node:os";
import {spawnSync} from "node:child_process";
const require=createRequire(import.meta.url);
const meteora=require.resolve("@meteora-ag/dlmm");
const web3=require.resolve("@solana/web3.js");
const bn=require.resolve("bn.js");

function claim(scene){
  const root=mkdtempSync(join(tmpdir(),"offline-fee-"));
  const dir=join(root,"dlmm_terminal","executor");
  try {
    mkdirSync(dir,{recursive:true});
    mkdirSync(join(root,"lp_terminal","executors"),{recursive:true});
    for(const name of ["claim_fee","safety","recovery","../../lp_terminal/executors/trace"])
      copyFileSync(new URL(name+".mjs",import.meta.url),join(dir,name+".mjs"));
    function stub(name,body){
      const at=join(dir,"node_modules",name);
      mkdirSync(at,{recursive:true});
      writeFileSync(join(at,"index.js"),body);
    }
    stub("@solana/web3.js",`module.exports=require(${JSON.stringify(web3)});`);
    stub("@meteora-ag/dlmm",`
      const SDK=require(${JSON.stringify(meteora)});
      const DLMM=SDK.default??SDK;
      const BN=require(${JSON.stringify(bn)});
      const {Transaction,SystemProgram,PublicKey}=require("@solana/web3.js");
      const scene=process.env.SCENE;
      const positionData={feeX:new BN(scene==="x"?1:0),feeY:new BN(scene==="y"?1:0)};
      if(scene==="missing") delete positionData.feeY;
      DLMM.create=async connection=>({
        lbPair:{tokenXMint:PublicKey.unique(),tokenYMint:new PublicKey("So11111111111111111111111111111111111111112")},
        getPosition:async publicKey=>({publicKey,positionData:{...positionData,owner:scene==="wrong-owner"?PublicKey.unique():global.owner}}),
        // Never replace the SDK's zero-fee predicate or claimSwapFee.
        claimSwapFee:DLMM.prototype.claimSwapFee,
        program:{provider:{connection}},
        createClaimSwapFeeMethod:async({owner})=>scene==="empty-build"?[]:[
          new Transaction().add(SystemProgram.transfer({fromPubkey:owner,toPubkey:owner,lamports:0}))
        ]
      });
      if (scene==="empty-build") positionData.feeX=new BN(1);
      module.exports=SDK;
    `);
    writeFileSync(join(dir,"keys.mjs"),`
      import {createRequire} from "node:module";
      const {Keypair}=createRequire(import.meta.url)("@solana/web3.js");
      export function loadSigner(){const signer=Keypair.generate();global.owner=signer.publicKey;return signer}
    `);
    writeFileSync(join(dir,"rpc.mjs"),`
      import {createRequire} from "node:module";
      const {PublicKey,Transaction}=createRequire(import.meta.url)("@solana/web3.js");
      let sends=0;
      export const trackedSend=fn=>fn();
      export const rpcStats=()=>({sends});
      export const connectionFor=()=>({
        getLatestBlockhash:async()=>({blockhash:PublicKey.default.toBase58(),lastValidBlockHeight:200}),
        getBlockHeight:async()=>100,
        simulateTransaction:async()=>({value:{err:null,unitsConsumed:60000}}),
        sendRawTransaction:async raw=>{
          if(!Transaction.from(raw).verifySignatures()) throw Error("bad signature");
          sends++;throw Error("lost reply");
        },
        getSignatureStatuses:async()=>({value:[{err:null,confirmationStatus:"confirmed"}]}),
        getTransaction:async sig=>({transaction:{signatures:[sig],message:{accountKeys:[global.owner]}},
          meta:{err:null,preBalances:[100],postBalances:[110],preTokenBalances:[],postTokenBalances:[]}})
      });
    `);
    const {PublicKey}=require(web3);
    const r=spawnSync(process.execPath,[join(dir,"claim_fee.mjs"),"--pool",String(PublicKey.unique()),
      "--position",String(PublicKey.unique())],{cwd:dir,encoding:"utf8",timeout:12000,
      env:{PATH:process.env.PATH,LP_OFFLINE:"1",LP_PRACTICE_MODE:"true",SOLANA_RPC_URL:"fixture",SCENE:scene}});
    const result=JSON.parse(r.stdout.trim().split("\n").at(-1));
    assert.equal(r.status,result.ok?0:1);
    return result;
  } finally {rmSync(root,{recursive:true,force:true});}
}
test("Meteora zero fees are an unsent skip",()=>{
  const r=claim("zero");
  assert.equal(r.ok,true);
  assert.equal(r.noop,true);
  assert.equal(r.sent,false);
  assert.equal(r.rpc.sends,0);
});
for(const side of ["x","y"])test("one raw fee unit on side "+side+" still claims",()=>{
  const r=claim(side);
  assert.equal(r.ok,true);
  assert.equal(r.rpc.sends,1);
  assert.equal(r.signatures.length,1);
});
for(const scene of ["missing","wrong-owner","empty-build"])test(scene+" cannot report a successful claim",()=>{
  const r=claim(scene);
  assert.equal(r.ok,false);
  assert.equal(r.sent,false);
  assert.notEqual(r.noop,true);
});
