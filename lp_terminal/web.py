"""Unified Multi-Chain Web Server for LP Terminal (Elysium · Robinhood Chain · Solana DLMM)."""
from __future__ import annotations

import concurrent.futures
import gzip
import ipaddress
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__
from .adapters.evm.adapter import EvmAdapter
from .adapters.solana.adapter import SolanaAdapter
from .cli import DATA, REPO_ROOT, load_chain_config, load_env, practice_mode
from .core import auto, chains, feed, journal, narrative, notify, settings

STATIC = Path(__file__).resolve().parent / "web"
TP_CHOICES = (3, 5, 10, 20)
_TAILSCALE = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))

ADAPTERS: dict[str, EvmAdapter | SolanaAdapter] = {}
STORES: dict[str, auto.Store] = {}
_watch_lock = threading.Lock()


def _git_version() -> str:
    try:
        out = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=str(REPO_ROOT), stderr=subprocess.DEVNULL, text=True).strip()
        return f"v{__version__} · {out}" if out else f"v{__version__}"
    except Exception:
        return f"v{__version__}"


VERSION = _git_version()


def init_runtime() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    feed.init(DATA)
    for cid in chains.CHAIN_ORDER:
        if cid not in ADAPTERS:
            ADAPTERS[cid] = SolanaAdapter(cid, DATA) if cid == "solana" else EvmAdapter(cid, DATA)
        if cid not in STORES:
            STORES[cid] = auto.Store(DATA / cid)


def _watchlist_path() -> Path:
    return DATA / "watchlist.json"


def get_watchlist() -> list[str]:
    with _watch_lock:
        p = _watchlist_path()
        try:
            d = json.loads(p.read_text())
            return d if isinstance(d, list) else []
        except Exception:
            return []


def toggle_watchlist(key: str) -> list[str]:
    with _watch_lock:
        lst = get_watchlist()
        if key in lst:
            lst.remove(key)
        else:
            lst.append(key)
        p = _watchlist_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(lst, indent=1))
        return lst


def is_allowed_address(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    if any(ip in net for net in _TAILSCALE):
        return True
    allow_lan = os.environ.get("LP_WEB_ALLOW_LAN", "").strip().lower() in ("1", "true", "yes")
    return allow_lan and ip.is_private


def get_pools(chain_id: str, force: bool = False) -> dict:
    init_runtime()
    if chain_id == "all":
        rows, pings = [], []
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
            futs = {ex.submit(ADAPTERS[c].pools, load_chain_config(c), force): c for c in chains.CHAIN_ORDER}
            for fut in concurrent.futures.as_completed(futs):
                try:
                    d = fut.result()
                    rows.extend(d.get("rows") or [])
                    for pg in d.get("ping") or []:
                        pings.append({**pg, "chain": futs[fut]})
                except Exception:
                    continue
        rows.sort(key=lambda r: ((r.get("feePctDay") or {}).get("1h") or -1), reverse=True)
        return {"chain": "all", "t": time.time(), "rows": rows[:300], "ping": pings}
    cid = chains.get_chain(chain_id)["id"]
    return ADAPTERS[cid].pools(load_chain_config(cid), force=force)


def get_portfolio(chain_id: str, wallet_override: str = "", force: bool = False) -> dict:
    init_runtime()
    cids = list(chains.CHAIN_ORDER) if chain_id == "all" else [chains.get_chain(chain_id)["id"]]
    all_rows, by_chain = [], {}
    rules_merged, global_cfg = {}, {}
    net = fees = pnl = dep = 0.0
    for cid in cids:
        ad = ADAPTERS[cid]
        w = wallet_override if (wallet_override and chain_id != "all") else ad.wallet_from_env()
        pf = ad.portfolio(w, load_chain_config(cid), force=force)
        av = STORES[cid].view()
        for r in pf.get("rows") or []:
            r["chain"] = cid
            all_rows.append(r)
        for gid, rl in (av.get("rules") or {}).items():
            rules_merged[f"{cid}:{gid}" if chain_id == "all" else gid] = {**rl, "chain": cid}
        if not global_cfg:
            global_cfg = av.get("global") or {}
        by_chain[cid] = {
            "wallet": w, "balances": pf.get("balances") or {},
            "netUsd": pf.get("netUsd") or 0, "feesUsd": pf.get("feesUsd") or 0,
            "pnlUsd": pf.get("pnlUsd") or 0, "count": len(pf.get("rows") or []),
            "keyReady": ad.key_configured(),
        }
        net += float(pf.get("netUsd") or 0)
        fees += float(pf.get("feesUsd") or 0)
        pnl += float(pf.get("pnlUsd") or 0)
        dep += float(pf.get("depositUsd") or 0)
    return {
        "chain": chain_id, "t": time.time(), "rows": all_rows, "byChain": by_chain,
        "netUsd": round(net, 2), "feesUsd": round(fees, 2), "pnlUsd": round(pnl, 2), "depositUsd": round(dep, 2),
        "auto": {"global": global_cfg, "rules": rules_merged},
        "tpChoices": list(TP_CHOICES), "practice": practice_mode(), "autoCheckSec": 60,
    }


def run_trade_action(chain_id: str, action: str, params: dict) -> dict:
    init_runtime()
    cid = chains.get_chain(chain_id)["id"]
    ad = ADAPTERS[cid]
    cfg = load_chain_config(cid)
    prac = practice_mode()
    wallet = str(params.get("wallet") or ad.wallet_from_env() or "").strip()
    sym = params.get("symbol") or params.get("token") or params.get("pool") or ""
    title = f"[{ad.meta['short']}] {action} {str(sym)[:16]}".strip()
    aid = feed.start(cid, action, title, symbol=str(sym) or None, auto_=bool(params.get("_auto")), practice=prac)
    try:
        res = ad.execute(action, params, wallet, cfg, prac, on_step=lambda m: feed.step(aid, m))
        status = "simulated" if res.get("dryRun") else ("done" if res.get("ok") else "failed")
        feed.finish(aid, status, res)
        if res.get("ok") and not res.get("dryRun") and action in ("close", "closeswap"):
            journal.record(DATA, {
                "ts": time.time(), "chain": cid, "symbol": params.get("symbol"),
                "pool": params.get("pool"), "how": action, "auto": bool(params.get("_auto")),
                "depositUsd": params.get("depositUsd"), "pnlUsd": params.get("pnlUsd"),
                "pnlPct": params.get("pnlPct"), "heldHours": params.get("heldHours"),
            })
        return res
    except Exception as exc:
        err = {"ok": False, "error": str(exc)[:260]}
        feed.finish(aid, "failed", err)
        return err


def _chain_auto_loop(chain_id: str) -> None:
    store = STORES[chain_id]
    store.recover(time.time())
    while True:
        cfg = load_chain_config(chain_id)
        wait_s = max(30, int(float(cfg["web"].get("autoExitCheckMin", 1)) * 60))
        time.sleep(wait_s)
        try:
            ad = ADAPTERS[chain_id]
            w = ad.wallet_from_env()
            if not w or not ad.key_configured():
                continue
            pf = ad.portfolio(w, cfg, force=True)

            def _exec(action, rule, row, decision):
                act_map = {"exit": "closeswap", "reentry": "reenter", "flip": "flip"}
                return run_trade_action(chain_id, act_map.get(action, action), {
                    "id": row["id"], "pool": row.get("pool"), "symbol": row.get("symbol"),
                    "ids": [p["tokenId"] for p in row.get("positions") or [] if "tokenId" in p],
                    "to": decision.get("to"), "_auto": True,
                })

            auto.run_once(store, pf.get("rows") or [], bool(pf.get("partial")), time.time(), _exec,
                          say=lambda txt: notify.send(f"[{ad.meta['short']}] {txt}"))
        except Exception as exc:
            print(f"[auto:{chain_id}] {exc}", file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _refuse_outsider(self) -> bool:
        ip = (self.client_address or ("", 0))[0]
        if not is_allowed_address(ip):
            self._json({"ok": False, "error": "forbidden"}, 403)
            return True
        return False

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        use_gz = len(body) > 2048 and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if use_gz:
            body = gzip.compress(body, compresslevel=5)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: dict, code: int = 200) -> None:
        self._send(code, json.dumps(obj, default=str).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        if self._refuse_outsider():
            return
        u = urllib.parse.urlparse(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        ch = (q.get("chain") or "elysium").lower()
        try:
            if u.path == "/api/config":
                load_env(reload=True)
                init_runtime()
                ch_info = {}
                for cid in chains.CHAIN_ORDER:
                    ad = ADAPTERS[cid]
                    cfg = load_chain_config(cid)
                    ch_info[cid] = {
                        **{k: ad.meta[k] for k in ("id", "name", "short", "icon", "accent", "kind", "nativeSymbol", "defaultQuote", "dexLabel", "swapLabel", "explorerTx", "capabilities")},
                        "wallet": ad.wallet_from_env(),
                        "keyReady": ad.key_configured(),
                        "quotes": cfg["universe"]["quotes"],
                        "sizeUsd": cfg["position"]["defaultSizeUsd"],
                    }
                return self._json({
                    "version": VERSION, "practice": practice_mode(),
                    "order": list(chains.CHAIN_ORDER), "chains": ch_info,
                    "pin": bool(os.environ.get("LP_WEB_PIN")),
                })
            if u.path == "/api/pools":
                return self._json(get_pools(ch, q.get("force") == "1"))
            if u.path == "/api/portfolio":
                return self._json(get_portfolio(ch, q.get("wallet") or "", q.get("force") == "1"))
            if u.path == "/api/tight":
                init_runtime()
                cid = chains.get_chain(ch)["id"]
                ad = ADAPTERS[cid]
                if not isinstance(ad, EvmAdapter):
                    return self._json({"ok": False, "error": "Tight range hanya untuk EVM (Elysium / RH)"}, 400)
                return self._json(ad.tight_view(load_chain_config(cid), float(q.get("width") or 2), float(q.get("target") or 5)))
            if u.path == "/api/auto":
                init_runtime()
                cid = chains.get_chain("elysium" if ch == "all" else ch)["id"]
                st = STORES[cid]
                return self._json({**st.view(), "chain": cid, "log": st.log_tail(25), "practice": practice_mode(), "tpChoices": list(TP_CHOICES)})
            if u.path == "/api/activity":
                return self._json(feed.recent(ch))
            if u.path == "/api/review":
                days = float(q.get("days") or 0) or None
                return self._json(journal.review(journal.load(DATA, ch), days))
            if u.path == "/api/journal.csv":
                csv_bytes = journal.to_csv(journal.load(DATA, ch)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="lp_terminal_journal_{datetime.now():%Y%m%d}.csv"')
                self.send_header("Content-Length", str(len(csv_bytes)))
                self.end_headers()
                self.wfile.write(csv_bytes)
                return
            if u.path == "/api/settings":
                cid = chains.get_chain("elysium" if ch == "all" else ch)["id"]
                return self._json({
                    "chain": cid,
                    "form": settings.form(load_chain_config(cid, True), load_chain_config(cid, False)),
                    "overlay": settings.load_overlay(DATA / cid / "settings.json"),
                })
            if u.path == "/api/watchlist":
                return self._json({"items": get_watchlist()})
            if u.path == "/api/swap/tokens":
                init_runtime()
                cid = chains.get_chain("elysium" if ch == "all" else ch)["id"]
                ad = ADAPTERS[cid]
                cfg = load_chain_config(cid)
                w = q.get("wallet") or ad.wallet_from_env()
                return self._json({
                    "ok": True, "chain": cid, "swapLabel": ad.meta["swapLabel"],
                    "tokens": ad.swap_tokens(w), "slippagePct": cfg["trade"].get("slippagePct", 1),
                    "maxBelowMarketPct": cfg["trade"].get("maxBelowMarketPct", 15), "practice": practice_mode(),
                })
            if u.path == "/api/swap/quote":
                init_runtime()
                cid = chains.get_chain("elysium" if ch == "all" else ch)["id"]
                ad = ADAPTERS[cid]
                cfg = load_chain_config(cid)
                w = q.get("wallet") or ad.wallet_from_env()
                return self._json(ad.swap_quote(w, q.get("token") or "", float(q.get("pct") or 100),
                                                float(q.get("slippage") or cfg["trade"].get("slippagePct", 1))))
            if u.path == "/api/narrative":
                return self._json({"ok": True, "result": narrative.cached(DATA, ch, q.get("token") or ""),
                                   "claudeCode": bool(narrative.find_claude())})
        except KeyError as exc:
            return self._json({"ok": False, "error": str(exc)}, 400)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"ok": False, "error": str(exc)[:300]}, 502)

        name = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
        f = (STATIC / name).resolve()
        if STATIC not in f.parents or not f.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png"}.get(f.suffix, "application/octet-stream")
        self._send(200, f.read_bytes(), ctype)

    def do_POST(self):
        if self._refuse_outsider():
            return
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self._json({"ok": False, "error": "bad json"}, 400)
        try:
            init_runtime()
            if self.path == "/api/activity/clear":
                return self._json({"ok": True, "cleared": feed.clear(), **feed.recent()})
            if self.path == "/api/watchlist":
                key = f"{body.get('chain')}:{str(body.get('pool') or '').lower()}"
                return self._json({"ok": True, "items": toggle_watchlist(key)})
            if self.path == "/api/narrative":
                cid = chains.get_chain(body.get("chain") or "elysium")["id"]
                return self._json(narrative.research(DATA, cid, str(body.get("token") or ""), str(body.get("symbol") or "")))
            if self.path == "/api/settings":
                cid = chains.get_chain(body.get("chain") or "elysium")["id"]
                ov = settings.save_overlay(DATA / cid / "settings.json", load_chain_config(cid, False), body.get("changes") or {})
                return self._json({"ok": True, "overlay": ov})
            if self.path == "/api/settings/reset":
                cid = chains.get_chain(body.get("chain") or "elysium")["id"]
                p = DATA / cid / "settings.json"
                if p.is_file():
                    p.unlink()
                return self._json({"ok": True})
            if self.path == "/api/auto/global":
                cid = chains.get_chain(body.get("chain") or "elysium")["id"]
                g = STORES[cid].set_global(body)
                return self._json({"ok": True, "auto": {**STORES[cid].view(), "global": g}})
            if self.path == "/api/auto/rule":
                cid = chains.get_chain(body.get("chain") or "elysium")["id"]
                gid = str(body["id"])
                store = STORES[cid]
                if body.get("merge"):
                    keys = ("tp", "sl", "trailStart", "trailDrop", "beAt", "above", "below", "flip")
                    cur = store.view()["rules"].get(gid) or {}
                    keep = {k: cur.get(k) for k in keys if cur.get(k) is not None}
                    if cur.get("sl") is not None:
                        keep["sl"] = abs(cur["sl"])
                    body = {**keep, **{k: v for k, v in body.items() if k in keys}}
                store.set_rule(gid, body, {"pool": body.get("pool"), "symbol": body.get("symbol")}, time.time())
                return self._json({"ok": True, "auto": store.view()})
            if self.path == "/api/auto/resume":
                cid = chains.get_chain(body.get("chain") or "elysium")["id"]
                gid = str(body["id"])
                if body.get("remove"):
                    STORES[cid].set_rule(gid, {}, None, time.time())
                else:
                    STORES[cid].patch(gid, {"status": "armed", "msg": "dilanjutkan manual", "fails": 0, "outSince": None})
                return self._json({"ok": True, "auto": STORES[cid].view()})
            if self.path.startswith("/api/trade/"):
                action = self.path.split("/api/trade/", 1)[1]
                cid = chains.get_chain(body.get("chain") or "elysium")["id"]
                return self._json(run_trade_action(cid, action, body))
        except (KeyError, ValueError) as exc:
            return self._json({"ok": False, "error": str(exc)}, 400)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"ok": False, "error": str(exc)[:300]}, 502)
        return self._send(404, b"not found", "text/plain")


def serve(host: str = "0.0.0.0", port: int = 8899) -> None:
    init_runtime()
    for cid in chains.CHAIN_ORDER:
        threading.Thread(target=_chain_auto_loop, args=(cid,), daemon=True).start()
    srv = ThreadingHTTPServer((host, port), Handler)
    mode = "PRACTICE (simulasi)" if practice_mode() else "LIVE"
    print(f"LP Terminal ({VERSION}) · {mode} · http://localhost:{port}", flush=True)
    print("Chains: Elysium (99901) · Robinhood Chain (4663) · Solana DLMM", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
