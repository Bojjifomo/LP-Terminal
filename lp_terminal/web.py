"""Unified Multi-Chain Web Server for LP Terminal (Elysium · Robinhood Chain · Solana DLMM).

Serves the full unabridged LP Terminal UI (every column, sparkline, visual mcap range bar,
liquidity depth, LP tape, Tight tab, PING strip, Trailing/Breakeven Auto, Swap -> USDC,
Review & Journal, Narrative, and 📡 Live Activity popup) across all 3 chains.
"""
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
from .core import auto, chains, feed, filters, journal, narrative, notify, settings, tight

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


def _jload(path: Path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def _jsave(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    tmp.replace(path)


def get_watchlist(chain_id: str) -> list[dict]:
    with _watch_lock:
        d = _jload(DATA / chain_id / "watchlist.json", [])
        return d if isinstance(d, list) else []


def toggle_watchlist(chain_id: str, pool: str, symbol: str = "") -> list[dict]:
    with _watch_lock:
        p = DATA / chain_id / "watchlist.json"
        lst = _jload(p, [])
        if not isinstance(lst, list):
            lst = []
        pid = pool.lower()
        if any((x.get("pool") if isinstance(x, dict) else x) == pid for x in lst):
            lst = [x for x in lst if (x.get("pool") if isinstance(x, dict) else x) != pid]
        else:
            lst.append({"pool": pid, "symbol": symbol, "at": time.time()})
        _jsave(p, lst)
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


def _resolve_chain(q: dict, headers, body: dict | None = None) -> str:
    raw = (q.get("chain") or (body or {}).get("chain") or headers.get("X-LP-Chain") or "elysium").strip().lower()
    return raw if raw in chains.CHAINS else "elysium"


def get_pools(chain_id: str, force: bool = False) -> dict:
    init_runtime()
    cid = chains.get_chain(chain_id)["id"]
    cfg = load_chain_config(cid)
    data = ADAPTERS[cid].pools(cfg, force=force)
    rows = data.get("rows") or []
    return {
        **data,
        "pingCfg": cfg["ping"],
        "index": {"pools": len(rows), "coverageHours": 1.0, "swaps": sum(int((r.get("swaps") or {}).get("1h") or 0) for r in rows)},
        "ethUsd": data.get("ethUsd") or None,
    }


def get_portfolio(chain_id: str, wallet_override: str = "", force: bool = False) -> dict:
    init_runtime()
    cid = chains.get_chain(chain_id)["id"]
    cfg = load_chain_config(cid)
    ad = ADAPTERS[cid]
    w = wallet_override.strip() or ad.wallet_from_env()
    pf = ad.portfolio(w, cfg, force=force)
    bal = pf.get("balances") or {}
    # Normalize balances keys so full app.js displays wallet cleanly for all 3 chains
    norm_bal = {
        "usdc": bal.get("quote"),
        "hype": bal.get("native"),
        "whype": 0,
        "quoteSymbol": bal.get("quoteSymbol") or ad.meta["defaultQuote"],
        "nativeSymbol": bal.get("nativeSymbol") or ad.meta["nativeSymbol"],
        **bal,
    }
    return {
        **pf,
        "balances": norm_bal,
        "auto": STORES[cid].view(),
        "autoCheckSec": max(30, int(float(cfg["web"].get("autoExitCheckMin", 1)) * 60)),
        "practice": practice_mode(),
        "leftovers": [],
        "exitsCfg": cfg.get("exits") or {},
        "tpChoices": list(TP_CHOICES),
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

    def _is_local(self) -> bool:
        try:
            return ipaddress.ip_address((self.client_address or ("", 0))[0]).is_loopback
        except ValueError:
            return False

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
        ch = _resolve_chain(q, self.headers)
        try:
            init_runtime()
            if u.path == "/api/config":
                load_env(reload=True)
                cfg = load_chain_config(ch)
                ad = ADAPTERS[ch]
                w = ad.wallet_from_env()
                return self._json({
                    "chain": ch, "order": list(chains.CHAIN_ORDER),
                    "cfg": cfg, "version": VERSION, "executor": None,
                    "index": {"pools": 0, "coverageHours": 1.0},
                    "maxPositionUsd": filters.max_position_usd(cfg), "rpc": {},
                    "practice": practice_mode(),
                    "trade": {
                        "enabled": ad.key_configured(), "wallet": w, "error": None,
                        "pin": bool(os.environ.get("LP_WEB_PIN")), "local": self._is_local(),
                        "practice": practice_mode(), "envCheck": None,
                    },
                    "wallet": w,
                })
            if u.path == "/api/heartbeat":
                return self._json({"ok": True})
            if u.path == "/api/pools":
                return self._json(get_pools(ch, q.get("force") == "1"))
            if u.path == "/api/search":
                term = (q.get("q") or "").strip().lower()
                rows = get_pools(ch, False).get("rows") or []
                hit = [r for r in rows if not term or term in f"{r.get('symbol')} {r.get('token')} {r.get('pool')}".lower()]
                return self._json({"rows": hit[:50]})
            if u.path == "/api/portfolio":
                return self._json(get_portfolio(ch, q.get("wallet") or "", q.get("force") == "1"))
            if u.path == "/api/balances":
                ad = ADAPTERS[ch]
                w = q.get("wallet") or ad.wallet_from_env()
                bal = ad.balances(w)
                return self._json({"ok": bool(bal.get("ok")), "wallet": w, "usdc": bal.get("quote"), "hype": bal.get("native"), "whype": 0, **bal})
            if u.path == "/api/tight":
                ad = ADAPTERS[ch]
                if not isinstance(ad, EvmAdapter):
                    return self._json({"ok": False, "error": "Tight range hanya untuk EVM (Elysium / RH)"}, 400)
                tv = ad.tight_view(load_chain_config(ch), float(q.get("width") or 2), float(q.get("target") or 5))
                tv.update(auto=STORES[ch].view(), log=STORES[ch].log_tail(12), autoCheckSec=60, practice=practice_mode())
                return self._json(tv)
            if u.path == "/api/auto":
                st = STORES[ch]
                return self._json({**st.view(), "chain": ch, "log": st.log_tail(25), "autoCheckSec": 60,
                                   "practice": practice_mode(), "tpChoices": list(TP_CHOICES)})
            if u.path == "/api/series":
                return self._json({"pool": (q.get("pool") or "").lower(), "points": []})
            if u.path == "/api/depth":
                return self._json({"ok": True, "bins": [], "t": time.time()})
            if u.path == "/api/lptape":
                return self._json({"ok": True, "events": [], "hours": float(q.get("hours") or 6)})
            if u.path == "/api/activity":
                return self._json(feed.recent(q.get("scope") or "all"))
            if u.path == "/api/review":
                days = float(q.get("days") or 0) or None
                scope = q.get("scope") or ch
                return self._json(journal.review(journal.load(DATA, scope), days))
            if u.path == "/api/journal.csv":
                csv_bytes = journal.to_csv(journal.load(DATA, q.get("scope") or ch)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="lp_terminal_journal_{ch}_{datetime.now():%Y%m%d}.csv"')
                self.send_header("Content-Length", str(len(csv_bytes)))
                self.end_headers()
                self.wfile.write(csv_bytes)
                return
            if u.path == "/api/prefs":
                return self._json(_jload(DATA / ch / "ui_prefs.json", {}))
            if u.path == "/api/watchlist":
                return self._json({"rows": get_watchlist(ch)})
            if u.path == "/api/settings":
                return self._json({
                    "chain": ch,
                    "form": settings.form(load_chain_config(ch, True), load_chain_config(ch, False)),
                    "overlay": settings.load_overlay(DATA / ch / "settings.json"),
                })
            if u.path == "/api/swap/tokens":
                ad = ADAPTERS[ch]
                cfg = load_chain_config(ch)
                w = q.get("wallet") or ad.wallet_from_env()
                return self._json({
                    "ok": True, "chain": ch, "swapLabel": ad.meta["swapLabel"],
                    "tokens": ad.swap_tokens(w), "slippagePct": cfg["trade"].get("slippagePct", 1),
                    "via": cfg["trade"].get("swapVia", "auto"),
                    "maxBelowMarketPct": cfg["trade"].get("maxBelowMarketPct", 15), "practice": practice_mode(),
                })
            if u.path == "/api/swap/quote":
                ad = ADAPTERS[ch]
                cfg = load_chain_config(ch)
                w = q.get("wallet") or ad.wallet_from_env()
                return self._json(ad.swap_quote(w, q.get("token") or "", float(q.get("pct") or 100),
                                                float(q.get("slippage") or cfg["trade"].get("slippagePct", 1))))
            if u.path == "/api/narrative":
                tok = q.get("mint") or q.get("token") or ""
                return self._json({"ok": True, "result": narrative.cached(DATA, ch, tok),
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
        u = urllib.parse.urlparse(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self._json({"ok": False, "error": "bad json"}, 400)
        ch = _resolve_chain(q, self.headers, body)
        try:
            init_runtime()
            if u.path == "/api/activity/clear":
                return self._json({"ok": True, "cleared": feed.clear(), **feed.recent()})
            if u.path == "/api/prefs":
                p = DATA / ch / "ui_prefs.json"
                cur = _jload(p, {})
                cur.update(body if isinstance(body, dict) else {})
                _jsave(p, cur)
                return self._json(cur)
            if u.path == "/api/watchlist":
                return self._json({"ok": True, "rows": toggle_watchlist(ch, str(body.get("pool") or ""), str(body.get("symbol") or ""))})
            if u.path == "/api/decide":
                return self._json({"ok": True})
            if u.path == "/api/narrative":
                tok = str(body.get("mint") or body.get("token") or "")
                return self._json(narrative.research(DATA, ch, tok, str(body.get("symbol") or "")))
            if u.path == "/api/tight/plan":
                rev = tight.review_open(
                    tick=int(body.get("tick") or 0), spacing=int(body.get("spacing") or 60),
                    width_pct=float(body.get("widthPct") or 2), usd=float(body.get("usd") or 100),
                    quote_is_token0=False, fee_ppm=3000, slippage_bps=int(body.get("slippageBps") or 100),
                    gross_pct_per_hour=None,
                )
                return self._json(rev)
            if u.path == "/api/settings":
                changes = body.get("changes") if "changes" in body else body
                ov = settings.save_overlay(DATA / ch / "settings.json", load_chain_config(ch, False), changes or {})
                return self._json({"ok": True, "overlay": ov, "cfg": load_chain_config(ch, True)})
            if u.path == "/api/settings/reset":
                p = DATA / ch / "settings.json"
                if p.is_file():
                    p.unlink()
                return self._json({"ok": True, "cfg": load_chain_config(ch, True)})
            if u.path == "/api/auto/global":
                g = STORES[ch].set_global(body)
                return self._json({"ok": True, "auto": {**STORES[ch].view(), "global": g}})
            if u.path == "/api/auto/rule":
                gid = str(body["id"])
                store = STORES[ch]
                if body.get("merge"):
                    keys = ("tp", "sl", "trailStart", "trailDrop", "beAt", "above", "below", "flip")
                    cur = store.view()["rules"].get(gid) or {}
                    keep = {k: cur.get(k) for k in keys if cur.get(k) is not None}
                    if cur.get("sl") is not None:
                        keep["sl"] = abs(cur["sl"])
                    body = {**keep, **{k: v for k, v in body.items() if k in keys}}
                store.set_rule(gid, body, {"pool": body.get("pool"), "symbol": body.get("symbol")}, time.time())
                return self._json({"ok": True, "auto": store.view()})
            if u.path == "/api/auto/resume":
                gid = str(body["id"])
                if body.get("remove"):
                    STORES[ch].set_rule(gid, {}, None, time.time())
                else:
                    STORES[ch].patch(gid, {"status": "armed", "msg": "dilanjutkan manual", "fails": 0, "outSince": None})
                return self._json({"ok": True, "auto": STORES[ch].view()})
            if u.path.startswith("/api/trade/"):
                action = u.path.split("/api/trade/", 1)[1]
                return self._json(run_trade_action(ch, action, body))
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
