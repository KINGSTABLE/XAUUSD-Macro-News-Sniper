#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
XAUUSD FOMC SNIPER  —  General Live FOMC & Fed-Driver Indicator
=================================================================
Built in the exact same live-indicator style as NFP (xauusd_news_sniper.py),
generalized for ALL FOMC meetings in ANY year with zero required flags.

INSTALL (once):
    pip install curl_cffi selectolax

RUN:
    python fomc_sniper.py --fullscreen            # GUI fullscreen (F11 toggles)
    python fomc_sniper.py                         # GUI window
    python fomc_sniper.py --no-gui                # terminal only
    python fomc_sniper.py --test                  # fake FOMC release to test screen/sound
    python fomc_sniper.py --probs hold=88,hike25=12  # optional FedWatch override

═══════════════════════════════════════════════════════════════════════════
FOMC FACTORS THAT AFFECT XAUUSD  (all researched, all tracked & scored)
═══════════════════════════════════════════════════════════════════════════
 A. FOMC RELEASE FACTORS (14:00 ET — scored as a composite before signaling):
    1. Rate Decision Surprise (0.30): Actual vs Forecast (auto from FF/TE or --probs)
    2. Dot Plot / SEP Path    (0.25): Median funds rate vs --dots-expect or prev SEP
    3. Statement Tone         (0.20): Hawkish vs dovish phrases vs prev statement
    4. Dissent Votes          (0.10): Hawkish vs dovish dissents on the vote
    5. Forward Guidance       (0.10): Policy path language shifts vs prev statement
    6. Balance Sheet (QT/QE)  (0.05): Runoff slowdown/end or Treasury purchases
    7. Press Conference 14:30 (manual h/d/n hotkeys): often REVERSES 14:00 spike

 B. DATA-DEPENDENT FED FACTORS (tracked live on FF + TE just like NFP):
    • Inflation : Core PCE, PCE, Core CPI, CPI, Core PPI, PPI, ECI
    • Labor     : Non-Farm Payrolls, Unemployment Rate (-1), AHE, Claims (-1), JOLTS
    • Growth    : GDP, Retail Sales, ISM Manufacturing/Services PMI

    Polarity: +1 = higher-than-forecast is USD-BULLISH => SELL XAUUSD
              -1 = higher-than-forecast is USD-BEARISH => BUY  XAUUSD
═══════════════════════════════════════════════════════════════════════════
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import platform
import queue
import re
import sys
import threading
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:
    from backports.zoneinfo import ZoneInfo              # type: ignore

try:
    from curl_cffi import requests as http
    IMPERSONATE = True
except ImportError:
    import requests as http                              # type: ignore
    IMPERSONATE = False

try:
    from selectolax.lexbor import LexborHTMLParser as HTMLParser
except ImportError:
    try:
        from selectolax.parser import HTMLParser          # type: ignore
    except ImportError:
        sys.exit("Missing dependency.  Run:  pip install curl_cffi selectolax")

# =============================================================================
# CONFIG
# =============================================================================
POLL_INTERVAL   = 1.0        # s between calendar polls (FF, TE)
FED_POLL        = 0.5        # s between federalreserve.gov polls on FOMC day
WORKERS_PER_SRC = 3
REQ_TIMEOUT     = 4.0
TARGET_CURRENCY = "USD"
DEDUPE_WINDOW   = 900
FOMC_WAIT_SEC   = 3.0        # max s to wait for SEP/FF rate alongside statement
SCORE_THR       = 0.25       # |score| >= this => BUY / SELL
SCORE_STRONG    = 0.75       # |score| >= this => STRONG
FLASH_SECONDS   = 60
FLASH_MS        = 300
LOG_FILE        = "fomc_sniper.log"
PROXY           = os.environ.get("NEWS_PROXY")

CAL_SOURCES = {
    "FF": dict(url="https://www.forexfactory.com/calendar?day=today", cookie_env="FF_COOKIE"),
    "TE": dict(url="https://tradingeconomics.com/united-states/calendar", cookie_env="TE_COOKIE"),
}

BASE = "https://www.federalreserve.gov"
stmt_url = lambda d: f"{BASE}/newsevents/pressreleases/monetary{d:%Y%m%d}a.htm"
sep_url  = lambda d: f"{BASE}/monetarypolicy/fomcprojtabl{d:%Y%m%d}.htm"
BPS = {"hold": 0, "hike25": 25, "hike50": 50, "hike75": 75, "hike100": 100,
       "cut25": -25, "cut50": -50, "cut75": -75, "cut100": -100}

# FOMC calendar & Fed rate-path drivers (exact NFP RULES table style)
# (category, regex, polarity)  +1 = higher-than-forecast USD-bullish (=> SELL gold)
#                              -1 = higher-than-forecast USD-bearish (=> BUY gold)
RULES = [
    ("FED_RATE",  r"federal funds rate|interest rate decision|fed funds", +1),
    ("PCE",       r"\bpce\b", +1),
    ("CPI",       r"\bcpi\b|consumer price|inflation rate", +1),
    ("PPI",       r"\bppi\b|producer price", +1),
    ("NFP",       r"non.?farm\s*(employment|payrolls?)|\bnfp\b", +1),
    ("UNEMP",     r"unemployment rate", -1),
    ("CLAIMS",    r"jobless claims|unemployment claims", -1),
    ("AHE",       r"average hourly earnings|avg hourly earnings", +1),
    ("JOLTS",     r"jolts|job openings", +1),
    ("ECI",       r"employment cost index|unit labor costs", +1),
    ("GDP",       r"\bgdp\b", +1),
    ("RETAIL",    r"retail sales|retail control", +1),
    ("PMI",       r"\bism\b|\bpmi\b", +1),
]
RULES = [(c, re.compile(p, re.I), pol) for c, p, pol in RULES]
FOMC_CAL_RX = re.compile(
    r"fomc|federal funds rate|fed chair|powell|warsh|interest rate decision", re.I)

# =============================================================================
# HAWKISH / DOVISH STATEMENT PHRASE LIBRARIES
# =============================================================================
HAWK_PHRASES = [re.compile(p, re.I) for p in (
    r"inflation (?:remains|has remained|is|was) (?:somewhat )?(?:elevated|above|too high|running above|unacceptably high)",
    r"inflation has (?:moved up|increased|picked up|risen|accelerated)",
    r"inflation (?:expectations|risks?) (?:have|has)? ?(?:moved|shifted|tilted)? ?(?:higher|upward|to the upside)",
    r"upside risks?\s+(?:to\s+)?(?:inflation|prices|the inflation outlook)",
    r"risks?[^.]{0,40}tilted (?:to|toward) the upside",
    r"inflation is heading in the wrong direction",
    r"not yet (?:confident|convinced) that inflation",
    r"additional (?:policy )?(?:firming|tightening|increases|rate increases)",
    r"further (?:policy )?(?:firming|tightening|increases)",
    r"prepared to (?:raise|increase|tighten|adjust|firm)",
    r"appropriate to (?:raise|increase|tighten|maintain a? ?restrictive)",
    r"keeping policy restrictive for (?:an extended|a longer|some) (?:period|time)",
    r"needs? to remain restrictive",
    r"(?:solid|strong|robust|brisk|above.?trend) (?:pace|growth|expansion)",
    r"(?:strong|robust) pace",
    r"(?:will )?deliver price stability",
    r"timel(?:y|ier) return (?:of inflation )?to (?:the Committee's )?2 percent",
    r"(?:domestic spending|demand) (?:has been|remains) resilient",
    r"capital investment (?:is|are) (?:strong|robust)",
    r"labor market (?:remains|has remained|conditions remain) (?:solid|strong|tight|resilient|very tight)",
    r"unemployment rate (?:has )?(?:edged down|remained low|declined|near historic)",
    r"job gains (?:have been|are|remain) (?:strong|solid|robust|well above)",
    r"wage (?:growth|pressures?) (?:remain|has remained|are) (?:elevated|strong|above)",
    r"continue (?:reducing|shrinking|running off|allowing .* to roll off)",
)]

DOVE_PHRASES = [re.compile(p, re.I) for p in (
    r"inflation (?:has )?(?:eased|moderated|cooled|declined|come down|moved closer|continued to ease)",
    r"inflation (?:is )?(?:moving|trending|heading) (?:sustainably )?(?:toward|to|closer to|back to) (?:the )?(?:2|two) percent",
    r"progress (?:toward|on) (?:the )?(?:2|two).?percent (?:target|objective|goal)",
    r"downside risks?\s+(?:to\s+)?(?:inflation|the inflation outlook|prices)",
    r"risks?[^.]{0,40}tilted (?:to|toward) the downside",
    r"inflation expectations (?:remain|are) (?:well.?)?anchored",
    r"(?:appropriate|may be appropriate|could be appropriate) to (?:begin|start|consider)?\s*(?:lower|reduc|eas|cut|recalibrat)",
    r"(?:lower|reduce|ease|cut|recalibrat)\s+.*policy rate",
    r"\bpatient\b|\bpause\b|\bon hold\b|\bwait and see\b",
    r"act flexibly",
    r"labor market (?:has )?(?:softened|weakened|cooled|loosened|deteriorat|begun to ease)",
    r"(?:job gains|growth|payrolls?) (?:have|has) (?:slowed|moderated|weakened|declined)",
    r"unemployment rate (?:has )?(?:edged up|moved up|risen|increased)",
    r"(?:economic activity|growth) (?:has )?(?:slowed|moderated|softened|weakened|stalled)",
    r"downside risks to (?:economic activity|employment|growth|the economic outlook)",
    r"slow(?:ing)?\s+(?:the\s+)?pace of (?:runoff|reduction|balance sheet)",
    r"(?:end|stop|halt|conclude|wind down)\s+.*?(?:runoff|reduction|balance sheet (?:reduction|shrink))",
    r"(?:begin|start|consider|resume|initiate)\s+.*?(?:purchas|buying|QE|asset purchases|Treasury securities)",
)]

FWD_HAWK = [re.compile(p, re.I) for p in (
    r"(?:further|additional) (?:increases|hikes|tightening) (?:may|could|will) be (?:needed|appropriate|warranted)",
    r"(?:expect|anticipate) .{0,30}(?:further|additional|more) (?:increases|tightening)",
    r"(?:keep|maintain).*target range.*restrictive",
)]
FWD_DOVE = [re.compile(p, re.I) for p in (
    r"(?:expect|anticipate) .{0,30}(?:begin|start) (?:lower|reduc|cut|eas)",
    r"(?:well|sufficiently|adequately) (?:positioned|placed) to (?:respond|assess|evaluate)",
    r"extent and timing of additional adjustments",
    r"data.?dependent",
)]
BS_HAWK = [re.compile(p, re.I) for p in (
    r"(?:accelerat|increas|expand).*pace of (?:runoff|reduction|balance.?sheet)",
    r"continue.*reducti",
)]
BS_DOVE = [re.compile(p, re.I) for p in (
    r"slow.*pace of (?:runoff|reduction|balance.?sheet)",
    r"(?:end|stop|halt|conclude|cease|wind down).*(?:runoff|reduction|quantitative tightening|QT)",
    r"(?:resume|begin|start|initiate).*(?:purchas|buying|QE|quantitative easing|Treasury securities)",
)]

# =============================================================================
# LOGGING / TERMINAL COLOURS
# =============================================================================
log = logging.getLogger("fomc_sniper")
log.setLevel(logging.INFO)
_fh = RotatingFileHandler(LOG_FILE, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d  %(message)s", "%Y-%m-%d %H:%M:%S"))
log.addHandler(_fh)

if platform.system() == "Windows":
    os.system("")
ANSI = {"BUY": "\033[1;92m", "SELL": "\033[1;91m", "CHECK": "\033[1;93m",
        "NEUTRAL": "\033[1;97m", "END": "\033[0m"}


def now_str() -> str:
    return datetime.now().astimezone().strftime("%H:%M:%S.%f")[:-3]


# =============================================================================
# VALUE PARSING & CLASSIFICATION
# =============================================================================
_RANGE = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s*[-\u2013]\s*(\d+(?:\.\d+)?)\s*%?\s*$")
_NUM   = re.compile(r"([-+]?)\s*[$\u20ac\u00a3]?\s*([-+]?)(\d[\d,]*(?:\.\d+)?)\s*([KMBTkmbt])?")
_MULT  = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}


def parse_value(s: str) -> Optional[float]:
    if not s:
        return None
    s = s.replace("\u2212", "-").replace("\xa0", " ").strip()
    m = _RANGE.match(s)
    if m:
        return (float(m.group(1)) + float(m.group(2))) / 2
    m = _NUM.search(s)
    if not m:
        return None
    val = float(m.group(3).replace(",", ""))
    if m.group(4):
        val *= _MULT[m.group(4).upper()]
    return -val if "-" in (m.group(1), m.group(2)) else val


def _frac(s: str) -> float:
    s = s.strip()
    m = re.fullmatch(r"(\d+)[- ](\d+)/(\d+)", s)
    if m:
        return int(m.group(1)) + int(m.group(2)) / int(m.group(3))
    m = re.fullmatch(r"(\d+)/(\d+)", s)
    return int(m.group(1)) / int(m.group(2)) if m else float(s)


def classify(name: str):
    for cat, rx, pol in RULES:
        if rx.search(name):
            return cat, pol
    return None


def canon_key(name: str, rule) -> str:
    n = name.lower()
    if rule is None:
        return re.sub(r"[^a-z0-9]+", " ", n).strip()
    cat = rule[0]
    core = "core" if "core" in n else ""
    per = "mm" if re.search(r"\bm/m\b|\bmom\b", n) else "yy" if re.search(r"\by/y\b|\byoy\b", n) else "qq" if re.search(r"\bq/q\b|\bqoq\b", n) else ""
    return f"{cat}|{core}|{per}"


# =============================================================================
# DATA CLASSES
# =============================================================================
@dataclass
class Event:
    src: str
    id: str
    name: str
    cur: str
    time: str
    impact: str
    actual: str
    forecast: str
    previous: str
    hint: str = ""


@dataclass
class Signal:
    key: str
    source: str
    name: str
    actual: str
    forecast: str
    previous: str
    action: str
    strength: str
    reason: str
    wall: str
    decide_us: float
    rtt_ms: float


# =============================================================================
# FED STATEMENT & SEP PARSERS
# =============================================================================
def _strip_html(body: bytes) -> str:
    tree = HTMLParser(body)
    paras = [re.sub(r"\s+", " ", p.text()).strip() for p in tree.css("p") if p.text(strip=True)]
    return re.sub(r"[\u2010-\u2015\u2212]", "-", " ".join(p for p in paras if len(p) > 50))


def parse_statement(body: bytes) -> Optional[dict]:
    text = _strip_html(body)
    if not re.search(r"federal funds rate", text, re.I):
        return None
    d = {
        "dec_bp": None, "lo": None, "hi": None,
        "hawk": 0, "dove": 0, "fwd_hawk": 0, "fwd_dove": 0,
        "bs_hawk": 0, "bs_dove": 0, "diss_h": 0, "diss_d": 0,
    }
    m = re.search(r"decided to (raise|increase|lower|reduce|maintain|keep)\b", text, re.I)
    if m:
        verb = m.group(1).lower()
        seg = text[m.end(): m.end() + 300]
        amt = re.search(r"by\s+(\d[\d\-/ ]*?)\s+percentage point", seg)
        rng = re.search(r"(?:to|at)\s+(\d[\d\-/.]*)\s+to\s+(\d[\d\-/.]*)\s+percent", seg)
        bp = round(_frac(amt.group(1)) * 100) if amt else 25
        d["dec_bp"] = bp if verb in ("raise", "increase") else -bp if verb in ("lower", "reduce") else 0
        if rng:
            d["lo"], d["hi"] = _frac(rng.group(1)), _frac(rng.group(2))

    d["hawk"] = sum(len(r.findall(text)) for r in HAWK_PHRASES)
    d["dove"] = sum(len(r.findall(text)) for r in DOVE_PHRASES)
    d["fwd_hawk"] = sum(len(r.findall(text)) for r in FWD_HAWK)
    d["fwd_dove"] = sum(len(r.findall(text)) for r in FWD_DOVE)
    d["bs_hawk"] = sum(len(r.findall(text)) for r in BS_HAWK)
    d["bs_dove"] = sum(len(r.findall(text)) for r in BS_DOVE)

    dm = re.search(r"Voting against[^:]*?(?:were|was|:)\s*(.+?)(?=\.\s*(?:For media|Implementation|$)|$)", text, re.I)
    if dm:
        diss_block = dm.group(1).strip()
        if not re.match(r"none\b", diss_block, re.I):
            dec = d["dec_bp"] or 0
            for clause in re.split(r"\s*;\s*(?:and\s+)?", diss_block):
                cm = re.match(r"^(?:and\s+)?(.+?),\s*who\s+(.+)$", clause.strip(), re.I)
                if not cm:
                    continue
                who_str, reason = cm.group(1), cm.group(2).lower()
                n = len([x for x in re.split(r",\s*(?:and\s+)?|\s+and\s+", who_str) if x.strip()])
                if "did not support" in reason and "easing bias" in reason:
                    d["diss_h"] += n
                    continue
                if "no change" in reason or "maintain" in reason or "keep" in reason:
                    pref_bp = 0
                else:
                    amt_m = re.search(r"by\s+(\d[\d\-/ ]*?)\s+percentage point", reason)
                    step = round(_frac(amt_m.group(1)) * 100) if amt_m else 25
                    if any(w in reason for w in ("raise", "increase")):
                        pref_bp = step
                    elif any(w in reason for w in ("lower", "reduce", "cut")):
                        pref_bp = -step
                    else:
                        continue
                if pref_bp > dec:
                    d["diss_h"] += n
                elif pref_bp < dec:
                    d["diss_d"] += n
    return d


def parse_sep(body: bytes) -> Optional[dict]:
    tree = HTMLParser(body)
    text = re.sub(r"\s+", " ", " ".join(el.text(strip=True) or "" for el in tree.css("td, th, p")))
    m = re.search(r"Federal funds rate\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", text)
    if not m:
        return None
    out = {"med": [float(x) for x in m.groups()]}
    for key, pat in (("gdp", r"Change in real GDP"), ("unemp", r"Unemployment rate"), ("pce", r"PCE inflation")):
        gm = re.search(rf"{pat}\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", text)
        if gm:
            out[key] = [float(x) for x in gm.groups()]
    return out


# =============================================================================
# COMPOSITE FOMC SCORER (6 factors)
# =============================================================================
class FomcScorer:
    W = {"decision": 0.30, "dots": 0.25, "tone": 0.20,
         "dissents": 0.10, "fwd_guide": 0.10, "bal_sheet": 0.05}

    def __init__(self):
        self.stmt: Optional[dict] = None
        self.sep: Optional[dict] = None
        self.prev_stmt: Optional[dict] = None
        self.prev_sep: Optional[dict] = None
        self.meeting_year: Optional[int] = None
        self.prev_sep_year: Optional[int] = None
        self.exp_bp: Optional[float] = None
        self.cal_rate_diff_bp: Optional[float] = None     # fallback from FF/TE Actual - Forecast
        self.cal_rate_str: str = ""
        self.dots_exp: Optional[list[float]] = None
        self.signal_count = 0

    def components(self) -> dict[str, tuple[Optional[float], str]]:
        c = {}
        clip = lambda v, lim: max(-lim, min(lim, v))
        st, pv = self.stmt, self.prev_stmt

        # 1. Rate Decision (uses --probs if given, else live FF/TE Actual vs Forecast!)
        if st and st["dec_bp"] is not None:
            rng = f" to {st['lo']:g}-{st['hi']:g}%" if st["lo"] is not None else ""
            if self.exp_bp is not None:
                c["decision"] = (clip((st["dec_bp"] - self.exp_bp) / 25, 3),
                                 f"decision {st['dec_bp']:+d}bp{rng} vs priced {self.exp_bp:+.1f}bp")
            elif self.cal_rate_diff_bp is not None:
                c["decision"] = (clip(self.cal_rate_diff_bp / 25, 3),
                                 f"decision {st['dec_bp']:+d}bp{rng} ({self.cal_rate_str})")
            else:
                c["decision"] = (None, f"decision {st['dec_bp']:+d}bp{rng} (waiting calendar forecast)")
        elif self.cal_rate_diff_bp is not None:
            c["decision"] = (clip(self.cal_rate_diff_bp / 25, 3), self.cal_rate_str)

        # 2. Dot Plot / SEP
        if self.sep:
            m = self.sep["med"]
            ref = self.dots_exp
            if not ref and self.prev_sep:
                ref = list(self.prev_sep["med"])
                if self.meeting_year and self.prev_sep_year and self.meeting_year > self.prev_sep_year:
                    shift = self.meeting_year - self.prev_sep_year
                    if shift < len(ref):
                        ref = ref[shift:]
            if ref and len(ref) >= 2:
                d0 = (m[0] - ref[0]) / 0.25
                d1 = (m[1] - ref[1]) / 0.25
                d2 = (m[2] - ref[2]) / 0.25 if len(m) > 2 and len(ref) > 2 else 0
                c["dots"] = (clip(0.3 * d0 + 0.5 * d1 + 0.2 * d2, 3),
                             f"dots {'/'.join(f'{x:g}' for x in m[:3])} vs {'/'.join(f'{x:g}' for x in ref[:3])}")
            else:
                c["dots"] = (None, f"dots {m[0]:g}/{m[1]:g}")

        # 3. Statement Tone
        if st and pv:
            dh, dd = st["hawk"] - pv["hawk"], st["dove"] - pv["dove"]
            c["tone"] = (clip(0.4 * (dh - dd), 2), f"tone hawk {dh:+d} / dove {dd:+d}")
        elif st:
            c["tone"] = (None, f"tone hawk:{st['hawk']} dove:{st['dove']}")

        # 4. Dissents
        if st and pv:
            nn, npv = st["diss_h"] - st["diss_d"], pv["diss_h"] - pv["diss_d"]
            if st["dec_bp"] != pv["dec_bp"]:
                npv = 0
            c["dissents"] = (clip(0.5 * (0.6 * nn + 0.4 * (nn - npv)), 2),
                             f"dissents {st['diss_h']}H/{st['diss_d']}D (last {pv['diss_h']}H/{pv['diss_d']}D)")
        elif st:
            c["dissents"] = (None, f"dissents {st['diss_h']}H/{st['diss_d']}D")

        # 5. Forward Guidance
        if st and pv:
            fh, fd = st["fwd_hawk"] - pv["fwd_hawk"], st["fwd_dove"] - pv["fwd_dove"]
            c["fwd_guide"] = (clip(0.5 * (fh - fd), 2), f"fwd hawk {fh:+d} / dove {fd:+d}")

        # 6. Balance Sheet
        if st and pv:
            bh, bd = st["bs_hawk"] - pv["bs_hawk"], st["bs_dove"] - pv["bs_dove"]
            c["bal_sheet"] = (clip(0.5 * (bh - bd), 1.5), f"bal_sheet hawk {bh:+d} / dove {bd:+d}")

        return c

    def build(self, src: str, t_recv_ns: int, rtt_ms: float, is_update: bool = False) -> Signal:
        comp = self.components()
        acc, tw = 0.0, 0.0
        for name, (sv, _) in comp.items():
            if sv is not None:
                acc += self.W.get(name, 0) * sv
                tw += self.W.get(name, 0)
        sc = acc / tw if tw else None
        parts = " | ".join(t for _, t in comp.values())
        if sc is None:
            action, strength, why = "CHECK", "", "Read statement manually | " + parts
        else:
            action = "SELL" if sc >= SCORE_THR else "BUY" if sc <= -SCORE_THR else "NEUTRAL"
            dec = comp.get("decision", (None,))[0]
            strong = abs(sc) >= SCORE_STRONG or (dec is not None and abs(dec) >= 0.8 and action != "NEUTRAL")
            strength = "" if action == "NEUTRAL" else ("STRONG" if strong else "MILD")
            tail = {"SELL": "hawkish => SELL gold", "BUY": "dovish => BUY gold",
                    "NEUTRAL": "priced in / mixed => NO TRADE"}[action]
            why = f"score {sc:+.3f} | {parts} => {tail}"

        st = self.stmt
        actual = (f"{st['dec_bp']:+d}bp" if st and st["dec_bp"] is not None else self.cal_rate_str or "RELEASED")
        if self.sep:
            actual += f" | dots {'/'.join(f'{x:g}' for x in self.sep['med'][:3])}"
        self.signal_count += 1
        return Signal(f"FOMC|{'UPD' + str(self.signal_count) if is_update else '1'}", src,
                      "FOMC Composite" + (" UPDATE" if is_update else ""), actual,
                      f"{self.exp_bp:+.1f}bp priced" if self.exp_bp is not None else "Calendar Forecast",
                      "", action, strength, why, now_str(),
                      (time.perf_counter_ns() - t_recv_ns) / 1000.0, rtt_ms)


# =============================================================================
# CALENDAR PARSERS (FF + TE — exact NFP template)
# =============================================================================
def _t(node) -> str:
    return node.text(strip=True).replace("\xa0", "").strip() if node is not None else ""


def parse_ff(body: bytes) -> Optional[list[Event]]:
    tree = HTMLParser(body)
    rows = tree.css("tr.calendar__row")
    if not rows:
        return None
    out, last_time = [], ""
    for row in rows:
        eid = row.attributes.get("data-event-id")
        if not eid:
            continue
        t = _t(row.css_first("td.calendar__time"))
        if t:
            last_time = t
        imp = ""
        sp = row.css_first("td.calendar__impact span")
        if sp is not None:
            c = sp.attributes.get("class") or ""
            imp = "High" if "red" in c else "Medium" if "orange" in c else "Low" if "yellow" in c else ""
        acell = row.css_first("td.calendar__actual")
        hint = ""
        if acell is not None:
            for tag in [acell] + acell.css("span"):
                cls = (tag.attributes.get("class") or "").split()
                if "better" in cls:
                    hint = "better"; break
                if "worse" in cls:
                    hint = "worse"; break
        out.append(Event("FF", eid,
                         _t(row.css_first("span.calendar__event-title")) or _t(row.css_first("td.calendar__event")),
                         _t(row.css_first("td.calendar__currency")), last_time, imp,
                         _t(acell), _t(row.css_first("td.calendar__forecast")),
                         _t(row.css_first("td.calendar__previous")), hint))
    return out


def parse_te(body: bytes) -> Optional[list[Event]]:
    tree = HTMLParser(body)
    rows = tree.css("tr[data-id]")
    if not rows and tree.css_first(".calendar-table") is None and tree.css_first("#calendar") is None:
        return None
    out = []
    for row in rows:
        a = row.attributes
        name = a.get("data-event") or a.get("data-category") or _t(row.css_first("a.calendar-event"))
        if not name:
            continue
        fc = _t(row.css_first('[id="consensus"]')) or _t(row.css_first('[id="forecast"]'))
        out.append(Event("TE", a.get("data-id", ""), name, TARGET_CURRENCY,
                         _t(row.css_first("td")), "",
                         _t(row.css_first('[id="actual"]')), fc,
                         _t(row.css_first('[id="previous"]'))))
    return out


PARSERS = {"FF": parse_ff, "TE": parse_te}


# =============================================================================
# SINGLE-EVENT DECISION (for Fed data-dependent releases: PCE, CPI, NFP, etc.)
# =============================================================================
def decide_single(ev: Event, t_recv_ns: int, rtt_ms: float) -> Signal:
    rule = classify(ev.name)
    a, f = parse_value(ev.actual), parse_value(ev.forecast)
    usd, strength, why = None, "", ""
    if a is not None and f is not None:
        diff = a - f
        pct = abs(diff) / abs(f) * 100 if f else None
        if abs(diff) < 1e-12:
            usd, why = 0, f"Actual {ev.actual} ~ Forecast {ev.forecast}: in line"
        elif rule:
            usd = (1 if diff > 0 else -1) * rule[1]
            rel = ">" if diff > 0 else "<"
            why = f"Actual {ev.actual} {rel} Forecast {ev.forecast}"
            if pct is not None:
                why += f" ({diff / abs(f) * 100:+.1f}%)"
        elif ev.hint:
            usd = 1 if ev.hint == "better" else -1
            why = f"FF colour says '{ev.hint}' vs forecast"
        else:
            why = "No numeric rule - check manually"
        if pct is not None and usd:
            strength = "STRONG" if pct >= 10.0 else "MILD"
    elif ev.hint:
        usd = 1 if ev.hint == "better" else -1
        why = f"No numeric forecast - FF colour says '{ev.hint}'"
        strength = "LOW-CONF"
    else:
        why = "Statement/event released - check tone manually"

    if usd is None:
        action = "CHECK"
    elif usd == 0:
        action = "NEUTRAL"
    elif usd > 0:
        action, why = "SELL", why + "  =>  USD stronger  =>  SELL gold"
    else:
        action, why = "BUY", why + "  =>  USD weaker  =>  BUY gold"

    return Signal(canon_key(ev.name, rule), ev.src, ev.name, ev.actual, ev.forecast, ev.previous,
                  action, strength, why, now_str(), (time.perf_counter_ns() - t_recv_ns) / 1000.0, rtt_ms)


# =============================================================================
# ALERTS
# =============================================================================
def _beep(action: str):
    def run():
        try:
            if platform.system() == "Windows":
                import winsound
                f = 1800 if action == "BUY" else 700 if action == "SELL" else 1200
                for _ in range(4):
                    winsound.Beep(f, 220)
            else:
                for _ in range(4):
                    sys.stdout.write("\a"); sys.stdout.flush(); time.sleep(0.25)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


def alert_now(sig: Signal):
    c, e = ANSI.get(sig.action, ""), ANSI["END"]
    print(f"\n{c}{'=' * 72}\n  {sig.action} XAUUSD   [{sig.source}] {sig.name}  {sig.strength}\n"
          f"  Actual {sig.actual} | Forecast {sig.forecast} | Previous {sig.previous}\n"
          f"  {sig.reason}\n  {sig.wall}   compute {sig.decide_us:.0f} us   http rtt {sig.rtt_ms:.0f} ms\n"
          f"{'=' * 72}{e}\n", flush=True)
    log.info("SIGNAL %s | %s | %s | A=%s F=%s P=%s | %s | decide=%.0fus rtt=%.0fms",
             sig.action, sig.source, sig.name, sig.actual, sig.forecast, sig.previous,
             sig.reason, sig.decide_us, sig.rtt_ms)
    if sig.action != "NEUTRAL":
        _beep(sig.action)


# =============================================================================
# ENGINE (combines FF/TE calendar + Fed statement/SEP into one unified indicator)
# =============================================================================
class Engine:
    def __init__(self, out_q: queue.Queue, scorer: FomcScorer, fire_existing: bool = False):
        self.lock = threading.Lock()
        self.q = out_q
        self.scorer = scorer
        self.seen: dict = {}
        self.baselined: set = set()
        self.fired: dict = {}
        self.pending: dict[str, list[Event]] = {}
        self.fire_existing = fire_existing
        self.fomc_fired = False
        self.fomc_last_action: Optional[str] = None
        self._fomc_timer: Optional[threading.Timer] = None
        self.expect_sep = False

    @staticmethod
    def relevant(e: Event) -> bool:
        if e.cur != TARGET_CURRENCY:
            return False
        return (classify(e.name) is not None or FOMC_CAL_RX.search(e.name) is not None
                or (e.src == "FF" and e.impact in ("High", "Medium")))

    def ingest_calendar(self, src: str, events: list[Event], t_recv_ns: int, rtt_ms: float):
        with self.lock:
            first = src not in self.baselined
            pend = []
            got_fomc_cal = False
            for e in events:
                if e.actual:
                    k = (src, e.id)
                    if k in self.seen:
                        continue
                    self.seen[k] = e.actual
                    if first and not self.fire_existing:
                        continue
                    if not self.relevant(e):
                        continue
                    # Is this the Federal Funds Rate / FOMC Statement / SEP release itself?
                    rule = classify(e.name)
                    if rule and rule[0] == "FED_RATE":
                        a, f = parse_value(e.actual), parse_value(e.forecast)
                        if a is not None and f is not None:
                            self.scorer.cal_rate_diff_bp = (a - f) * 100.0
                            self.scorer.cal_rate_str = f"Rate {e.actual} vs F:{e.forecast}"
                        got_fomc_cal = True
                        continue
                    if re.search(r"fomc\s+statement|fomc\s+economic\s+projections|dot\s+plot", e.name, re.I):
                        got_fomc_cal = True
                        continue
                    self._emit(decide_single(e, t_recv_ns, rtt_ms))
                elif self.relevant(e):
                    pend.append(e)
                    if re.search(r"fomc economic projections|dot plot", e.name, re.I):
                        self.expect_sep = True
            self.pending[src] = pend
            self.baselined.add(src)

            if got_fomc_cal:
                if self.scorer.stmt is not None and (not self.expect_sep or self.scorer.sep is not None):
                    self._fire_fomc(src, t_recv_ns, rtt_ms)
                elif self._fomc_timer is None:
                    self._fomc_timer = threading.Timer(
                        FOMC_WAIT_SEC, self._fomc_timer_fire, args=(src, t_recv_ns, rtt_ms))
                    self._fomc_timer.daemon = True
                    self._fomc_timer.start()

            if len(self.seen) > 5000:
                self.seen.clear()

    def ingest_fed_stmt(self, body: bytes, t_recv_ns: int, rtt_ms: float):
        with self.lock:
            data = parse_statement(body)
            if data is None:
                return
            self.scorer.stmt = data
            if not self.expect_sep or self.scorer.sep is not None:
                self._cancel_fomc_timer()
                self._fire_fomc("FED-STMT", t_recv_ns, rtt_ms)
            elif self._fomc_timer is None:
                self._fomc_timer = threading.Timer(
                    FOMC_WAIT_SEC, self._fomc_timer_fire, args=("FED-STMT", t_recv_ns, rtt_ms))
                self._fomc_timer.daemon = True
                self._fomc_timer.start()

    def ingest_fed_sep(self, body: bytes, t_recv_ns: int, rtt_ms: float):
        with self.lock:
            data = parse_sep(body)
            if data is None:
                return
            self.scorer.sep = data
            self._cancel_fomc_timer()
            self._fire_fomc("FED-SEP", t_recv_ns, rtt_ms)

    def _cancel_fomc_timer(self):
        if self._fomc_timer is not None:
            self._fomc_timer.cancel()
            self._fomc_timer = None

    def _fomc_timer_fire(self, src, t_recv_ns, rtt_ms):
        with self.lock:
            self._fomc_timer = None
            if not self.fomc_fired:
                self._fire_fomc(src, t_recv_ns, rtt_ms)

    def _fire_fomc(self, src: str, t_recv_ns: int, rtt_ms: float):
        sig = self.scorer.build(src, t_recv_ns, rtt_ms, is_update=self.fomc_fired)
        if not self.fomc_fired:
            self.fomc_fired = True
            self.fomc_last_action = sig.action
            alert_now(sig)
            self.q.put(("signal", sig))
        elif sig.action != self.fomc_last_action:
            self.q.put(("conflict", f"[{sig.wall}] !!! FOMC CHANGED {self.fomc_last_action} -> {sig.action}: {sig.reason}"))
            self.fomc_last_action = sig.action
            alert_now(sig)
            self.q.put(("signal", sig))
        else:
            self.q.put(("info", f"[{sig.wall}] {src} adds data - still {sig.action}: {sig.reason}"))

    def manual_presser(self, kind: str):
        action = {"h": "SELL", "d": "BUY", "n": "NEUTRAL"}[kind]
        with self.lock:
            self.scorer.signal_count += 1
            sig = Signal(f"FOMC|PRESSER{self.scorer.signal_count}", "MANUAL",
                         "FOMC Press Conference (manual)", "", "", "", action, "MANUAL",
                         f"Press conference tone '{kind}': {'hawkish' if kind == 'h' else 'dovish' if kind == 'd' else 'neutral'}",
                         now_str(), 0.0, 0.0)
            alert_now(sig)
            self.q.put(("signal", sig))

    def _emit(self, sig: Signal):
        now = time.monotonic()
        prev = self.fired.get(sig.key)
        if prev and now - prev[0] < DEDUPE_WINDOW:
            lag = (now - prev[0]) * 1000
            if prev[2] == sig.action:
                self.q.put(("info", f"[{sig.wall}] {sig.source} CONFIRMS {sig.action} ({sig.name}) +{lag:.0f} ms"))
            else:
                self.q.put(("conflict", f"[{sig.wall}] !!! CONFLICT: {sig.source} {sig.action} vs {prev[1]} {prev[2]} ({sig.name})"))
            return
        self.fired[sig.key] = (now, sig.source, sig.action)
        alert_now(sig)
        self.q.put(("signal", sig))


# =============================================================================
# SOURCE STATE + WORKERS
# =============================================================================
class SourceState:
    def __init__(self):
        self.backoff = 0.0
        self.backoff_until = 0.0
        self.last_ok = 0.0
        self.last_rtt = 0.0
        self.last_msg = "starting"
        self.requests = 0
        self.errors = 0
        self.last_hash = None
        self.workers = 0

    def ok(self, rtt, msg="OK"):
        self.last_ok, self.last_rtt, self.backoff, self.last_msg = time.monotonic(), rtt, 0.0, msg
        self.requests += 1

    def fail(self, msg, hard=False):
        self.errors += 1
        self.last_msg = msg
        if hard:
            self.backoff = min(60.0, self.backoff * 2 if self.backoff else 5.0)
            self.backoff_until = time.monotonic() + self.backoff
        log.info("SOURCE-ERROR %s", msg)

    def describe(self, name):
        now = time.monotonic()
        if self.backoff_until > now:
            return f"{name} BLOCKED ({self.last_msg}) retry {self.backoff_until - now:.0f}s", "#ff4040"
        if self.last_ok and now - self.last_ok < 5:
            col = "#ffd400" if "404" in self.last_msg else "#40ff70"
            return f"{name} {self.last_msg} {self.last_rtt:.0f}ms  req:{self.requests}", col
        return f"{name} {self.last_msg}  req:{self.requests} err:{self.errors}", "#ffd400"


def make_session():
    kw = {}
    if IMPERSONATE:
        kw["impersonate"] = "chrome"
        if PROXY:
            kw["proxies"] = {"http": PROXY, "https": PROXY}
        return http.Session(**kw)
    s = http.Session()
    if PROXY:
        s.proxies = {"http": PROXY, "https": PROXY}
    return s


class CalWorker(threading.Thread):
    def __init__(self, src, idx, n, engine, state, stop):
        super().__init__(daemon=True, name=f"{src}-{idx}")
        self.src, self.idx, self.n = src, idx, n
        self.engine, self.state, self.stop_ev = engine, state, stop
        cfg = CAL_SOURCES[src]
        self.url = cfg["url"]
        self.headers = {"Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-US,en;q=0.9",
                        "Cache-Control": "no-cache", "Pragma": "no-cache"}
        ck = os.environ.get(cfg["cookie_env"])
        if ck:
            self.headers["Cookie"] = ck
        self.parser = PARSERS[src]

    def run(self):
        sess = make_session()
        period = POLL_INTERVAL * self.n
        nxt = time.monotonic() + self.idx * POLL_INTERVAL
        self.state.workers += 1
        try:
            while not self.stop_ev.is_set():
                wait = nxt - time.monotonic()
                if wait > 0 and self.stop_ev.wait(wait):
                    break
                nxt = max(nxt + period, time.monotonic())
                if time.monotonic() < self.state.backoff_until:
                    continue
                try:
                    t0 = time.perf_counter_ns()
                    r = sess.get(self.url, headers=self.headers, timeout=REQ_TIMEOUT)
                    t1 = time.perf_counter_ns()
                    rtt = (t1 - t0) / 1e6
                    if r.status_code in (403, 429, 503):
                        self.state.fail(f"HTTP {r.status_code}", hard=True); continue
                    if r.status_code != 200:
                        self.state.fail(f"HTTP {r.status_code}"); continue
                    body = r.content
                    h = zlib.crc32(body)
                    if h == self.state.last_hash:
                        self.state.ok(rtt, "LIVE"); continue
                    events = self.parser(body)
                    if events is None:
                        self.state.fail("0 rows parsed", hard=True); continue
                    self.state.last_hash = h
                    self.state.ok(rtt, "LIVE")
                    self.engine.ingest_calendar(self.src, events, t1, rtt)
                except Exception as exc:
                    self.state.fail(f"{type(exc).__name__}")
                    try:
                        sess = make_session()
                    except Exception:
                        pass
        finally:
            self.state.workers -= 1


class FedWorker(threading.Thread):
    """Polls today's Fed statement / SEP URL directly (auto-generalized by today's NY date)."""

    def __init__(self, name, url, kind, engine, state, stop, fire_existing=False):
        super().__init__(daemon=True, name=name)
        self.url, self.kind = url, kind
        self.engine, self.state, self.stop_ev = engine, state, stop
        self.fire_existing = fire_existing
        self.baselined = False
        self.headers = {"Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-US,en;q=0.9",
                        "Cache-Control": "no-cache", "Pragma": "no-cache"}
        ck = os.environ.get("FED_COOKIE")
        if ck:
            self.headers["Cookie"] = ck

    def run(self):
        sess = make_session()
        self.state.workers += 1
        try:
            while not self.stop_ev.wait(FED_POLL):
                if time.monotonic() < self.state.backoff_until:
                    continue
                try:
                    t0 = time.perf_counter_ns()
                    r = sess.get(self.url, headers=self.headers, timeout=REQ_TIMEOUT)
                    t1 = time.perf_counter_ns()
                    rtt = (t1 - t0) / 1e6
                    if r.status_code == 404:
                        self.baselined = True
                        self.state.ok(rtt, "WAIT-404")
                        continue
                    if r.status_code in (403, 429, 503):
                        self.state.fail(f"HTTP {r.status_code}", hard=True); continue
                    if r.status_code != 200:
                        self.state.fail(f"HTTP {r.status_code}"); continue
                    body = r.content
                    h = zlib.crc32(body)
                    if h == self.state.last_hash:
                        self.state.ok(rtt, "GOT-200"); continue
                    self.state.last_hash = h
                    self.state.ok(rtt, "GOT-200")
                    if not self.baselined and not self.fire_existing:
                        self.baselined = True
                        continue
                    self.baselined = True
                    if self.kind == "stmt":
                        self.engine.ingest_fed_stmt(body, t1, rtt)
                    else:
                        self.engine.ingest_fed_sep(body, t1, rtt)
                except Exception as exc:
                    self.state.fail(f"{type(exc).__name__}")
                    try:
                        sess = make_session()
                    except Exception:
                        pass
        finally:
            self.state.workers -= 1


# =============================================================================
# DYNAMIC PREVIOUS FOMC STATEMENT / SEP DISCOVERY (NO HARDCODED DATES)
# =============================================================================
def prefetch_previous(scorer: FomcScorer, today_ny: dt.date):
    def run():
        try:
            sess = make_session()
            r = sess.get(f"{BASE}/monetarypolicy/fomccalendars.htm", timeout=10)
            if r.status_code != 200:
                return
            stmts = sorted({dt.datetime.strptime(d, "%Y%m%d").date()
                            for d in re.findall(r"monetary(\d{8})a\.htm", r.text)})
            seps  = sorted({dt.datetime.strptime(d, "%Y%m%d").date()
                            for d in re.findall(r"fomcprojtabl(\d{8})\.htm", r.text)})
            prev = max((d for d in stmts if d < today_ny), default=None)
            prev_sep = max((d for d in seps if d < today_ny), default=None)
            if prev:
                rs = sess.get(stmt_url(prev), timeout=10)
                if rs.status_code == 200:
                    scorer.prev_stmt = parse_statement(rs.content)
            if prev_sep:
                rp = sess.get(sep_url(prev_sep), timeout=10)
                if rp.status_code == 200:
                    scorer.prev_sep = parse_sep(rp.content)
                    scorer.prev_sep_year = prev_sep.year
            log.info("Prefetch baseline: prev_stmt=%s (%s) prev_sep=%s (%s)",
                     bool(scorer.prev_stmt), prev, bool(scorer.prev_sep), prev_sep)
        except Exception as exc:
            log.info("Prefetch failed: %s", exc)
    threading.Thread(target=run, daemon=True).start()


# =============================================================================
# GUI (Tkinter — identical layout to NFP sniper)
# =============================================================================
class GUI:
    COL = {"BUY": "#00ff00", "SELL": "#ff0000", "CHECK": "#ffd400", "NEUTRAL": "#ffffff"}
    TXT = {"BUY": "BUY XAUUSD", "SELL": "SELL XAUUSD", "CHECK": "CHECK MANUALLY", "NEUTRAL": "NO TRADE"}

    def __init__(self, tk, root, q, states, engine, fullscreen):
        self.tk, self.root, self.q, self.states, self.engine = tk, root, q, states, engine
        self.cur = None
        self.flash_until = 0.0
        self.on = True
        self.last_px = 0
        root.title("XAUUSD FOMC SNIPER")
        root.configure(bg="black")
        root.geometry("1280x820")
        if fullscreen:
            root.attributes("-fullscreen", True)
        root.bind("<F11>", lambda e: root.attributes("-fullscreen", not root.attributes("-fullscreen")))
        root.bind("<Escape>", lambda e: (root.attributes("-fullscreen", False), self.ack()))
        root.bind("<space>", lambda e: self.ack())

        bar = tk.Frame(root, bg="black")
        bar.pack(fill="x")
        self.clock = tk.Label(bar, fg="#88aacc", bg="black", font=("Consolas", 14, "bold"))
        self.clock.pack(side="right", padx=10)
        self.src_lbl = {}
        for name in states:
            lb = tk.Label(bar, fg="#ffd400", bg="black", font=("Consolas", 13, "bold"))
            lb.pack(side="left", padx=10)
            self.src_lbl[name] = lb

        self.big = tk.Label(root, text="WAITING FOR FOMC / USD NEWS", fg="#2a2a2a", bg="black",
                            font=("Helvetica", -110, "bold"))
        self.big.pack(fill="both", expand=True)
        self.big.bind("<Configure>", lambda e: self.fit())
        self.big.bind("<Button-1>", lambda e: self.ack())
        self.detail = tk.Label(root, text="", fg="white", bg="black", font=("Helvetica", -28, "bold"),
                               wraplength=1200)
        self.detail.pack(fill="x")
        self.meta = tk.Label(root, text="", fg="#888888", bg="black", font=("Consolas", 13))
        self.meta.pack(fill="x")
        self.upc = tk.Label(root, text="", fg="#ffb000", bg="black", font=("Consolas", 14),
                            justify="left", anchor="w")
        self.upc.pack(fill="x", padx=10, pady=4)
        self.logbox = tk.Text(root, height=9, bg="#0a0a0a", fg="#cccccc", font=("Consolas", 11),
                              borderwidth=0, state="disabled")
        self.logbox.pack(fill="x")
        for tag, col in (("BUY", "#00ff00"), ("SELL", "#ff3030"), ("CHECK", "#ffd400"),
                         ("NEUTRAL", "#ffffff"), ("info", "#7fb0ff"), ("conflict", "#ff9900")):
            self.logbox.tag_config(tag, foreground=col)
        root.after(20, self.pump)
        root.after(FLASH_MS, self.flash)
        root.after(250, self.tick)

    def fit(self):
        w, h = self.big.winfo_width(), self.big.winfo_height()
        n = max(len(self.big.cget("text")), 8)
        px = int(max(30, min(w / (n * 0.62), h * 0.8)))
        if px != self.last_px:
            self.last_px = px
            self.big.config(font=("Helvetica", -px, "bold"))

    def ack(self):
        self.cur = None
        self.big.config(text="WAITING FOR FOMC / USD NEWS", fg="#2a2a2a"); self.fit()

    def show(self, sig: Signal):
        col = self.COL[sig.action]
        self.cur = col
        self.on = True
        self.flash_until = time.monotonic() + FLASH_SECONDS
        self.big.config(text=self.TXT[sig.action], fg=col); self.fit()
        self.detail.config(text=f"[{sig.source}] {sig.name}  {sig.strength}", fg=col)
        self.meta.config(text=f"Actual {sig.actual}   Forecast {sig.forecast}   Previous {sig.previous}\n"
                              f"{sig.reason}\n{sig.wall}   compute {sig.decide_us:.0f} us   rtt {sig.rtt_ms:.0f} ms")
        self.logline(f"[{sig.wall}] {sig.action:<7} {sig.source} {sig.name}  A:{sig.actual} F:{sig.forecast} {sig.strength}", sig.action)
        try:
            self.root.deiconify(); self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(2500, lambda: self.root.attributes("-topmost", False))
        except Exception:
            pass

    def logline(self, text, tag):
        self.logbox.config(state="normal")
        self.logbox.insert("end", text + "\n", tag)
        self.logbox.see("end")
        self.logbox.config(state="disabled")

    def pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "signal":
                    self.show(payload)
                else:
                    self.logline(payload, kind)
        except queue.Empty:
            pass
        except Exception:
            log.exception("gui pump")
        self.root.after(15, self.pump)

    def flash(self):
        try:
            if self.cur:
                if time.monotonic() < self.flash_until:
                    self.on = not self.on
                    self.big.config(fg=self.cur if self.on else "#000000")
                else:
                    self.big.config(fg=self.cur)
        finally:
            self.root.after(FLASH_MS, self.flash)

    def tick(self):
        try:
            self.clock.config(text=now_str().split(".")[0] + "  " + datetime.now().astimezone().tzname())
            for name, st in self.states.items():
                txt, col = st.describe(name)
                self.src_lbl[name].config(text=txt, fg=col)
            p = self.engine.pending.get("FF") or self.engine.pending.get("TE") or []
            lines = ["UPCOMING (waiting for Actual):"]
            for e in p[:6]:
                lines.append(f"  {e.time:>8}  {e.name[:44]:<44} F:{e.forecast or '-':>8}  P:{e.previous or '-':>8}")
            self.upc.config(text="\n".join(lines))
        finally:
            self.root.after(250, self.tick)


# =============================================================================
# CLI / MAIN
# =============================================================================
def parse_probs(s: str) -> float:
    items = [kv.split("=") for kv in s.split(",")]
    tot = sum(float(v) for _, v in items)
    return sum(BPS[k.strip().lower()] * float(v) for k, v in items) / tot


def main():
    global POLL_INTERVAL, WORKERS_PER_SRC, SCORE_THR, SCORE_STRONG
    ap = argparse.ArgumentParser(description="XAUUSD FOMC Sniper — live calendar + Fed statement indicator")
    ap.add_argument("--no-gui", action="store_true")
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--test", action="store_true", help="inject one fake FOMC release to test screen + sound")
    ap.add_argument("--fire-existing", action="store_true", help="also signal on Actuals already out")
    ap.add_argument("--interval", type=float, default=POLL_INTERVAL)
    ap.add_argument("--workers", type=int, default=WORKERS_PER_SRC)
    ap.add_argument("--meeting-date", help="optional YYYY-MM-DD (default: today NY time)")
    ap.add_argument("--probs", help="optional FedWatch override, e.g. hold=90,hike25=10")
    ap.add_argument("--expect", choices=list(BPS), help="shortcut for --probs <choice>=100")
    ap.add_argument("--dots-expect", help="optional expected dots, e.g. 4.1,3.9,3.6")
    ap.add_argument("--threshold", type=float, default=SCORE_THR)
    ap.add_argument("--strong", type=float, default=SCORE_STRONG)
    args = ap.parse_args()

    POLL_INTERVAL, WORKERS_PER_SRC = max(0.2, args.interval), max(1, args.workers)
    SCORE_THR, SCORE_STRONG = args.threshold, args.strong

    today_ny = dt.date.fromisoformat(args.meeting_date) if args.meeting_date else datetime.now(ZoneInfo("America/New_York")).date()
    scorer = FomcScorer()
    scorer.meeting_year = today_ny.year
    probs = args.probs or (f"{args.expect}=100" if args.expect else None)
    if probs:
        scorer.exp_bp = parse_probs(probs)
    if args.dots_expect:
        scorer.dots_exp = [float(x) for x in args.dots_expect.split(",")]

    q: queue.Queue = queue.Queue()
    engine = Engine(q, scorer, fire_existing=args.fire_existing)
    states = {n: SourceState() for n in CAL_SOURCES}
    states["FED-STMT"] = SourceState()
    states["FED-SEP"] = SourceState()
    stop = threading.Event()
    workers: dict[tuple, threading.Thread] = {}

    def spawn_cal(src, i):
        w = CalWorker(src, i, WORKERS_PER_SRC, engine, states[src], stop)
        workers[(src, i)] = w
        w.start()

    for src in CAL_SOURCES:
        for i in range(WORKERS_PER_SRC):
            spawn_cal(src, i)

    w_stmt = FedWorker("FED-STMT", stmt_url(today_ny), "stmt", engine, states["FED-STMT"], stop, args.fire_existing)
    w_sep  = FedWorker("FED-SEP",  sep_url(today_ny),  "sep",  engine, states["FED-SEP"],  stop, args.fire_existing)
    w_stmt.start(); w_sep.start()
    workers[("FED-STMT", 0)] = w_stmt
    workers[("FED-SEP", 0)]  = w_sep

    prefetch_previous(scorer, today_ny)

    def watchdog():
        while not stop.wait(5):
            for (src, i), w in list(workers.items()):
                if not w.is_alive():
                    if src in CAL_SOURCES:
                        spawn_cal(src, i)
    threading.Thread(target=watchdog, daemon=True).start()

    if sys.stdin and sys.stdin.isatty():
        def keys():
            print("Press conference hotkeys: h+Enter=hawkish(SELL)  d+Enter=dovish(BUY)  n+Enter=neutral")
            for line in sys.stdin:
                k = line.strip().lower()[:1]
                if k in ("h", "d", "n"):
                    engine.manual_presser(k)
        threading.Thread(target=keys, daemon=True).start()

    if args.test:
        def fake():
            time.sleep(2)
            fake_body = b"""<html><body>
            <p>The Federal Open Market Committee decided to raise the target range for the
            federal funds rate by 1/2 percentage point to 5-1/4 to 5-1/2 percent.</p>
            <p>Economic activity is expanding at a strong pace. Domestic spending has been resilient.
            Inflation remains elevated and upside risks to inflation have increased. The labor market
            remains tight and job gains have been robust. Additional policy firming may be appropriate.
            The Committee is prepared to raise rates further and will deliver price stability.</p>
            <p>Voting for this action were all members. Voting against this action: none.</p>
            </body></html>"""
            if scorer.exp_bp is None:
                scorer.cal_rate_diff_bp = 50.0
                scorer.cal_rate_str = "Rate 5.50% vs F:5.00%"
            engine.ingest_fed_stmt(fake_body, time.perf_counter_ns(), 0.0)
        threading.Thread(target=fake, daemon=True).start()

    log.info("FOMC SNIPER STARTED date=%s probs=%s", today_ny, probs)
    print(f"XAUUSD FOMC SNIPER running — polling FF, TE + federalreserve.gov ({today_ny}). Ctrl+C to quit.")

    use_gui = not args.no_gui
    tk_mod = None
    if use_gui:
        try:
            import tkinter as tk_mod
            root = tk_mod.Tk()
        except Exception as exc:
            print(f"GUI unavailable ({exc}); falling back to terminal mode.")
            use_gui = False
    try:
        if use_gui:
            GUI(tk_mod, root, q, states, engine, args.fullscreen)
            root.mainloop()
        else:
            last_status = 0.0
            while True:
                try:
                    kind, payload = q.get(timeout=0.5)
                    if kind != "signal":
                        print(payload, flush=True)
                except queue.Empty:
                    pass
                if time.monotonic() - last_status > 30:
                    last_status = time.monotonic()
                    print("  status: " + " | ".join(st.describe(n)[0] for n, st in states.items()), flush=True)
    finally:
        stop.set()


if __name__ == "__main__":
    while True:
        try:
            main()
            break
        except KeyboardInterrupt:
            break
        except Exception:
            log.exception("CRASH - restarting in 3s")
            print("Crashed, restarting in 3 s (see log).")
            time.sleep(3)