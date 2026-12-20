"""Offline, browser-rendered smoke tests. Run python3 lp_terminal/tests/check_layout.py."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile

WEB=Path(__file__).resolve().parents[1]/"web"
MOCK=r"""
window.failures=[];
window.addEventListener("error",e=>failures.push(e.message));
window.addEventListener("unhandledrejection",e=>failures.push(String(e.reason)));
console.error=(...args)=>failures.push(args.join(" "));
const sample={id:"demo",pool:"pool",symbol:"ABC",price:98,rangeMin:95,rangeMax:120,
 quoteSymbol:"SOL",state:"in",valueUsd:90,depositUsd:100,feesUsd:4,ilUsd:-2,pnlUsd:-6,
 pnlPct:-6,positions:[{tokenId:"123"}],events:[],inRangeCount:1};
const fake={practice:true,paused:false,items:[],ok:true};
window.fetch=async input=>{
 const path=String(input).split("?")[0];
 if(!path.startsWith("/api/") || path.startsWith("/api/trade/")) {
   failures.push("Unexpected request "+path); throw Error("Forbidden request");
 }
 const data={
   "/api/execution":fake,"/api/prefs":{view:"portfolio"},
   "/api/config":{practice:true,wallet:"demo",cfg:{trade:{maxLossPct:5,slippagePct:1}},
      trade:{local:true,practice:true,enabled:true,wallet:"demo"}},
   "/api/portfolio":{t:Date.now()/1000,rows:[sample],auto:{rules:{},global:{}},balances:{}},
   "/api/pools":{rows:[],ping:{rows:[]},index:{}}, "/api/overview":{byChain:{}},
   "/api/activity":{items:[],tasks:[]},"/api/execution/preview":{check:{ok:true,missing:[]}}
 }[path]||{};
 return new Response(JSON.stringify(data),{status:200});
};
"""
TEST=r"""
addEventListener("load",()=>setTimeout(async()=>{
 const check=(ok,name)=>{if(!ok) failures.push(name)};
 try {
   setView("portfolio");
   await loadPortfolio();
   await syncDesk();
   const visible=el=>el.getBoundingClientRect().width>0;
   const fit=label=>{
     check(document.documentElement.scrollWidth<=innerWidth,label+" document overflow");
     for(const el of document.querySelectorAll("#ops,#viewPortfolio,.top,#viewPortfolio .tablewrap,.lcard,dialog[open]"))
       if (visible(el)) check(el.scrollWidth<=el.clientWidth+1,label+" overflow "+el.className+el.id);
   };
   check(document.querySelector("#practiceBar").textContent==="PRACTICE MODE","practice");
   check([...document.querySelectorAll(".rangeViz svg")].some(visible),"visible SVG");
   check(document.querySelector(".cover")?.textContent.includes("menutup"),"breakeven");
   fit("practice");
   if(innerWidth<=390) for(const el of document.querySelectorAll("#ops button,#chainSwitch button,#rangeFilter button,.lbtns button"))
     if(visible(el)) check(el.getBoundingClientRect().height>=44 && el.getBoundingClientRect().width>=44,"touch "+el.textContent);
   document.querySelector('[data-filter="out"]').click();
   check(!document.querySelector("#pfEmpty").classList.contains("hidden"),"empty");
   document.querySelector('[data-filter="all"]').click();
   fake.items=[{id:"demo",chain:chainId(),locked:true,action:"swap",status:"running"}];
   await syncDesk();
   const buttons=[...document.querySelectorAll('[data-act="close"]')].filter(visible);
   check(buttons.length>0 && buttons.every(b=>b.disabled),"locked");
   fit("locked");
   fake.items=[{id:"demo",chain:chainId(),requiresAttention:true,status:"partial",hashes:["a".repeat(88)]}];
   await showAttention();
   check(document.querySelector("#reviewItems").textContent.includes("partial"),"attention");
   fit("drawer");
   fake.items=[{id:"demo",chain:"solana",action:"reenter",operationId:"12345678abcdef",
     auto:false,stage:"swap",completedStages:["close_position"],checking:true,requiresAttention:true,
     status:"confirmation_unknown",hashes:["a".repeat(88),"b".repeat(88)]}];
   await syncDesk();
   const summary=()=>document.querySelector("#reviewItems").textContent;
   check(summary().includes("#12345678") && summary().includes("Manual"),"operation identity");
   fake.items=[{...fake.items[0],status:"partial",checking:false,swapOutcome:"expired"}];
   await syncDesk();
   check(summary().includes("Swap kedaluwarsa") && summary().includes("Belum ada bukti buka ulang"),"swap recovery");
   fit("partial swap");
   document.querySelector("#attentionDrawer").close();
   fake.items=[];
   fake.lastSolanaExpiry={action:"open",status:"expired",hashes:["a".repeat(88)],delivery:{result:"accepted",forwards:2}};
   await showAttention();
   check(document.querySelector("#reviewItems").textContent.includes("a".repeat(88)),"expired signature");
   check(!document.querySelector("#reviewItems [data-review]"),"no manual review on expired");
   fit("expired");
   document.querySelector("#attentionDrawer").close();
   fake.practice=false;fake.items=[];
   await syncDesk();
   check(document.querySelector("#practiceBar").textContent==="LIVE REAL MONEY","live");
   const pending=confirmLive("reenter",{id:"demo"}).catch(()=>{});
   await new Promise(resolve=>setTimeout(resolve,100));
   check(!document.querySelector("#signOff").disabled,"checklist");
   fit("pretrade");
   document.querySelector("#liveReview").close();
   await pending;
 } catch(e) {failures.push(String(e));}
 const el=document.createElement("output");
 el.id="layout-result";
 el.textContent=JSON.stringify({width:innerWidth,height:innerHeight,failures});
 document.body.prepend(el);
},500));
"""

def fixture():
    raw=(WEB/"index.html").read_text()
    raw=re.sub(r'<link [^>]+>', '',raw)
    styles="".join((WEB/name).read_text() for name in ("style.css","theme.css"))
    raw=raw.replace("</head>","<style>"+styles+"</style><script>"+MOCK+"</script></head>")
    for name in ("multichain.js","app.js"):
        raw=re.sub(r'<script src="'+name+r'[^"]*"></script>',
                   lambda _: "<script>"+(WEB/name).read_text()+"</script>",raw)
    return raw.replace("</body>","<script>"+TEST+"</script></body>")

def run_playwright(uri, viewports):
    from playwright.sync_api import sync_playwright
    import json
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("CHROME_BIN"))
        try:
            for w, h in viewports:
                page = browser.new_page(viewport={"width": w, "height": h})
                page_errors = []
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.goto(uri)
                page.wait_for_selector("#layout-result", timeout=15000)
                result = json.loads(page.locator("#layout-result").inner_text())
                if page_errors:
                    result["failures"].extend(page_errors)
                assert result == dict(width=w, height=h, failures=[]), result
                print(f"PASS {w}x{h}")
                page.close()
        finally:
            browser.close()


if __name__=="__main__":
    import json
    viewports = ((390, 844), (1280, 800))
    with tempfile.TemporaryDirectory() as tmp:
        page=Path(tmp)/"terminal.html"
        page.write_text(fixture())
        try:
            run_playwright(page.as_uri(), viewports)
        except ImportError:
            browser=os.getenv("CHROME_BIN") or shutil.which("chromium") or shutil.which("google-chrome") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
            for w,h in viewports:
                out=subprocess.run([browser,"--headless","--disable-background-networking","--no-first-run",
                    "--disable-extensions","--disable-gpu","--disable-sync","--disable-default-apps",
                    "--user-data-dir="+tmp+"/profile","--virtual-time-budget=6000",f"--window-size={w},{h}",
                    "--dump-dom",page.as_uri()],capture_output=True,text=True,check=True,timeout=40)
                match=re.search(r'<output id="layout-result">([^<]*)</output>',out.stdout)
                assert match,"No layout result"
                result=json.loads(match[1])
                assert result==dict(width=w,height=h,failures=[]),result
                print(f"PASS {w}x{h}")
