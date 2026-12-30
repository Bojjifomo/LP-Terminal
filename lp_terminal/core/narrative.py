"""What is publicly known about a token, from DexScreener and Google News. No AI and no API key.

Facts and links only, no verdict on how strong the story is: who talks about it is one tap away in the X search links.
Cached 6 hours per chain and token.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree

from ..adapters.base import http_json, ssl_context
from .chains import CHAINS

DEX = "https://api.dexscreener.com"
NEWS_DAYS = 14


def _cache_file(data_dir: Path, chain: str, token: str) -> Path:
    # Solana addresses differ by upper and lower case; the older files here were written by Claude Code
    safe = "".join(c for c in f"{chain}_{token}" if c.isalnum() or c in "_-")[:80]
    return Path(data_dir) / "narratives" / f"facts_{safe}.json"


def cached(data_dir: Path, chain: str, token: str, max_age_hours: float = 6.0) -> dict | None:
    if not token:
        return None
    try:
        d = json.loads(_cache_file(data_dir, chain, token).read_text())
        return {**d, "cached": True} if time.time() - float(d["t"]) <= max_age_hours * 3600 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _liq(p: dict) -> float:
    return _num((p.get("liquidity") or {}).get("usd"))


def _base(p: dict) -> dict:
    return p.get("baseToken") or {}


def _usd(v: float) -> str:
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= size:
            return f"${v / size:.1f}{unit}"
    return f"${v:.0f}"


def _age(seconds: float) -> str:
    return f"{seconds / 3600:.0f} jam" if seconds < 172800 else f"{seconds / 86400:.0f} hari"


def _news(name: str, symbol: str) -> list[dict]:
    """Newest headlines that name the token; Google also returns loosely related ones."""
    named = re.compile("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in {name, symbol} if w), re.I)
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": f'"{name}" (crypto OR token OR coin) when:{NEWS_DAYS}d', "hl": "en-US", "gl": "US", "ceid": "US:en"})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10, context=ssl_context()) as r:
        root = ElementTree.fromstring(r.read(2_000_000))
    out = []
    for it in root.iter("item"):
        try:
            at = parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
        except (TypeError, ValueError):
            continue
        link = it.findtext("link") or ""
        if named.search(it.findtext("title") or "") and time.time() - at <= NEWS_DAYS * 86400 and link.startswith("https://"):
            out.append({"title": (it.findtext("title") or "").strip(), "url": link, "at": at})
    return sorted(out, key=lambda n: -n["at"])[:3]


def _links(token: str, symbol: str) -> list[dict]:
    q = urllib.parse.quote
    return [{"title": "X: kontrak", "url": f"https://x.com/search?q={q(token)}&f=live"},
            {"title": f"X: ${symbol}", "url": f"https://x.com/search?q={q('$' + symbol)}&f=live"},
            {"title": "Google News", "url": f"https://news.google.com/search?q={q(symbol + ' crypto')}"},
            {"title": "Google: kontrak", "url": f"https://www.google.com/search?q={q(chr(34) + token + chr(34))}"}]


def research(data_dir: Path, chain: str, token: str, symbol: str) -> dict:
    slug = (CHAINS.get(chain) or {}).get("dexscreener")
    if not slug or not token:
        return {"ok": False, "error": "Token atau chain nggak dikenal"}
    q = urllib.parse.quote
    same = (lambda a: a == token) if chain == "solana" else (lambda a: (a or "").lower() == token.lower())
    with ThreadPoolExecutor(2) as ex:
        pairs_f = ex.submit(http_json, f"{DEX}/token-pairs/v1/{slug}/{q(token)}", timeout=10)
        twins_f = ex.submit(http_json, f"{DEX}/latest/dex/search?q={q(symbol)}", timeout=10) if symbol else None
        try:
            pairs = pairs_f.result()
        except Exception as exc:  # noqa: BLE001 - shown in the box, with the search links
            pairs, failed = None, str(exc)[:120]
        try:
            twins = (twins_f.result() or {}).get("pairs") or [] if twins_f else None
        except Exception:  # noqa: BLE001 - said in the text below
            twins = None
    links = _links(token, symbol)
    if pairs is None:
        return {"ok": False, "error": f"DexScreener gagal dibaca ({failed}). Coba lagi, atau cari manual:", "sources": links}
    own = [p for p in (pairs if isinstance(pairs, list) else []) if isinstance(p, dict) and same(_base(p).get("address"))]
    lines, now, whole = [], time.time(), twins is not None
    if own:
        top = max(own, key=_liq)
        name = _base(top).get("name") or symbol
        first = min((_num(p["pairCreatedAt"]) / 1000 for p in own if p.get("pairCreatedAt")), default=None)
        mcap = _num(top.get("marketCap") or top.get("fdv"))
        lines.append(f"**{name}** (${_base(top).get('symbol') or symbol})" + (f", pair pertama {_age(now - first)} lalu" if first else ""))
        lines.append(f"Mcap {_usd(mcap) if mcap else '?'} · likuiditas {_usd(sum(map(_liq, own)))} di {len(own)} pair · "
                     f"volume 24 jam {_usd(sum(_num((p.get('volume') or {}).get('h24')) for p in own))}")
        chg = top.get("priceChange") or {}
        if chg.get("h24") is not None:
            lines.append(f"Harga 24 jam {_num(chg['h24']):+.1f}%" + (f", 1 jam {_num(chg['h1']):+.1f}%" if chg.get("h1") is not None else ""))
        boosts = max(_num((p.get("boosts") or {}).get("active")) for p in own)
        if boosts:
            lines.append(f"Lagi pasang boost berbayar di DexScreener ({boosts:.0f})")
        site = {}
        for p in own:
            info = p.get("info") or {}
            for x in (info.get("websites") or []) + (info.get("socials") or []):
                if str(x.get("url") or "").startswith(("https://", "http://")):
                    site.setdefault(x["url"], x.get("type") or x.get("label") or "Website")
        lines.append("**Link resmi:** " + (", ".join(dict.fromkeys(site.values())) if site else "nggak ada yang terdaftar"))
        links = [{"title": t, "url": u} for u, t in site.items()][:4] + links
    else:
        name = symbol
        lines.append("Token ini belum ada di DexScreener.")
    if twins is None:
        lines.append("**Ticker kembar:** gagal dicek")
    else:
        other = {}
        for p in twins:
            b = _base(p)
            if p.get("chainId") == slug and (b.get("symbol") or "").lower() == symbol.lower() and not same(b.get("address")):
                other[b.get("address")] = max(other.get(b.get("address"), 0), _liq(p))
        big = max(other.values(), default=0)
        lines.append("**Ticker kembar di chain ini:** " + (
            f"{len(other)} token lain, yang terbesar likuiditasnya {_usd(big)}"
            + (". Lebih besar dari token ini, cek lagi alamat kontraknya" if big > max(map(_liq, own), default=0) else "")
            if other else "nggak ketemu di hasil pencarian"))
    try:
        news = _news(name, symbol) if name else []
        lines.append(f"**Berita {NEWS_DAYS} hari:** " + ("" if news else "nggak ketemu"))
        lines += [f"• {n['title']} ({_age(now - n['at'])} lalu)" for n in news]
        links += [{"title": f"Berita {i}", "url": n["url"]} for i, n in enumerate(news, 1)]
    except Exception:  # noqa: BLE001 - the rest still stands
        lines.append("**Berita:** gagal dicek")
        whole = False
    res = {"ok": True, "t": now, "chain": chain, "token": token, "symbol": symbol, "text": "\n".join(lines), "sources": links}
    if not whole:  # a source was down: ask again next time
        return res
    p = _cache_file(data_dir, chain, token)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(res))
    return res
