#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
XAUUSD CPI SNIPER  —  Composite Consumer-Price-Index Signal
=============================================================
Live economic-calendar watcher that collects ALL CPI sub-components,
scores them together, and tells you BUY or SELL XAUUSD.

INSTALL (once):
    pip install curl_cffi selectolax

RUN:
    python cpi_sniper.py                  # GUI, flashing BUY / SELL
    python cpi_sniper.py --fullscreen     # fullscreen (F11 toggles)
    python cpi_sniper.py --no-gui         # terminal only (VPS / headless)
    python cpi_sniper.py --test           # fires ONE fake CPI release to verify screen/sound

═══════════════════════════════════════════════════════════════════════════
CPI FACTORS THAT AFFECT XAUUSD  (all researched, all scored)
═══════════════════════════════════════════════════════════════════════════
 #  Factor                   Weight   Polarity   Notes
 1  Core CPI m/m             0.30     +1         THE most important single number; Fed's focus
 2  Core CPI y/y             0.15     +1         Shows trend trajectory
 3  Headline CPI m/m         0.20     +1         Algo knee-jerk driver
 4  Headline CPI y/y         0.10     +1         Media number, least actionable
 5  Cross-component agree.   0.15      —         All hot / all soft = amplified signal
 6  PPI context              0.10      —         PPI released 1-2 days prior: confirms / contradicts

 Polarity +1 → higher-than-forecast = USD stronger = SELL gold
           -1 → higher-than-forecast = USD weaker  = BUY  gold
           All CPI components are +1 (hotter = hawkish = SELL gold)

CAUSAL CHAIN:
    CPI Surprise → Fed Rate Expectations → Real Yields + USD → XAUUSD
    Hot CPI → hawkish Fed → higher real yields → stronger USD → SELL gold
    Soft CPI → dovish Fed → rate cuts priced → weaker  USD → BUY  gold

SURPRISE THRESHOLDS:
    Core CPI m/m : ±0.1% = meaningful,  ±0.2%+ = major
    Core CPI y/y : ±0.1% = meaningful,  ±0.2%+ = major
    Headline     : ±0.1-0.2% = meaningful,  ±0.3%+ = major
    Gold can move $20-50/oz on a 0.1% core surprise, $50-100+ on 0.2%+

KEY NUANCES:
    • Gold is NOT a short-term inflation hedge on CPI day.
      Higher CPI → hawkish Fed → higher real yields → LOWER gold.
    • Core CPI m/m trumps headline.  Hot headline + soft core = likely bullish gold.
    • Supercore (services ex-shelter): Powell's preferred.  Hot supercore = deeply
      embedded wage-driven inflation = VERY bearish gold.
    • Shelter/OER is 33-35% of CPI but lags real-time rents by 6-12 months.
      If core is hot ONLY because of OER, sell-off tends to be shallower.
    • PPI released 1-2 days before: if PPI and CPI surprise in the same direction
      the signal is STRONGER (market was already pre-positioned).

COMPOSITE SCORING:
    For each received component:
        surprise = (actual – forecast) × polarity / 0.1   (0.1 ppt = 1 unit)
    composite = Σ (weight × surprise)
    If all components surprise same direction → ×1.25  (agreement bonus)
    If PPI confirms CPI direction            → ×1.10  (PPI confirmation)
    Signal: composite ≥ +0.30 → SELL,  ≤ -0.30 → BUY,  else NEUTRAL
    STRONG when |composite| ≥ 0.80 or core surprise ≥ ±0.2%
═══════════════════════════════════════════════════════════════════════════
"""
from __future__ import annotations

import argparse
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
# CONFIGURATION
# =============================================================================
POLL_INTERVAL       = 1.0        # seconds between request launches, per source
WORKERS_PER_SRC     = 3          # staggered threads per source
REQ_TIMEOUT         = 4.0
TARGET_CURRENCY     = "USD"
DEDUPE_WINDOW       = 900        # s – same event from 2nd source = confirm
COMPONENT_WINDOW    = 2.5        # s – max wait to collect remaining CPI components if batch partial
MIN_COMPOSITE       = 0.30       # |score| below this => NO TRADE
STRONG_COMPOSITE    = 0.80       # |score| above this => STRONG
FLASH_SECONDS       = 60
FLASH_MS            = 300
LOG_FILE            = "cpi_sniper.log"
PROXY               = os.environ.get("NEWS_PROXY")

SOURCES = {
    "FF": dict(url="https://www.forexfactory.com/calendar?day=today", cookie_env="FF_COOKIE"),
    "TE": dict(url="https://tradingeconomics.com/united-states/calendar", cookie_env="TE_COOKIE"),
}

# ─────────────────────────────────────────────────────────────────────────────
# CPI COMPONENT DEFINITIONS
# ─────────────────────────────────────────────────────────────────────────────
# (key, regex, weight, polarity, surprise_unit)
# surprise_unit = the percentage-point difference that counts as "1 unit of surprise"
# Matches both ForexFactory ("Core CPI m/m") and TradingEconomics ("Core Inflation Rate MoM")
_MM = r"(?:m/m|\bmom\b|month[- ]over[- ]month)"
_YY = r"(?:y/y|\byoy\b|year[- ]over[- ]year)"
CPI_COMPONENTS = [
    ("CORE_MM",  re.compile(rf"(?:core\s+(?:cpi|inflation\s+rate|consumer\s+price)|cpi.*ex.*food.*energy).*{_MM}", re.I),
     0.30, +1, 0.1),
    ("CORE_YY",  re.compile(rf"(?:core\s+(?:cpi|inflation\s+rate|consumer\s+price)|cpi.*ex.*food.*energy).*{_YY}", re.I),
     0.15, +1, 0.1),
    ("HEAD_MM",  re.compile(rf"(?:\bcpi\b|consumer\s+price\s+index|inflation\s+rate).*{_MM}", re.I),
     0.20, +1, 0.1),
    ("HEAD_YY",  re.compile(rf"(?:\bcpi\b|consumer\s+price\s+index|inflation\s+rate).*{_YY}", re.I),
     0.10, +1, 0.1),
]

# PPI patterns (for context — released 1-2 days before CPI)
PPI_PATTERNS = [
    ("PPI_CORE_MM", re.compile(rf"(?:core\s+(?:ppi|producer\s+prices?)|ppi.*ex.*food.*energy).*{_MM}", re.I), +1),
    ("PPI_HEAD_MM", re.compile(rf"(?:\bppi\b|producer\s+prices?).*{_MM}", re.I), +1),
    ("PPI_CORE_YY", re.compile(rf"(?:core\s+(?:ppi|producer\s+prices?)|ppi.*ex.*food.*energy).*{_YY}", re.I), +1),
    ("PPI_HEAD_YY", re.compile(rf"(?:\bppi\b|producer\s+prices?).*{_YY}", re.I), +1),
]

# Other USD inflation-driving factors (same polarity table style as NFP sniper)
# (category, regex, polarity)  +1 = higher-than-forecast is USD-BULLISH (=> SELL gold)
#                              -1 = higher-than-forecast is USD-BEARISH (=> BUY gold)
INFLATION_RULES = [
    ("PPI",        r"\bppi\b|producer\s+prices?", +1),
    ("PCE",        r"\bpce\b", +1),
    ("IMPORT",     r"import\s+prices?|export\s+prices?", +1),
    ("INFL_EXP",   r"inflation\s+expectations|michigan.*inflation", +1),
    ("ISM_PRICE",  r"ism.*prices", +1),
    ("ECI",        r"employment\s+cost\s+index|unit\s+labor\s+costs", +1),
    ("AHE",        r"average\s+hourly\s+earnings|avg\s+hourly\s+earnings", +1),
]
INFLATION_RULES = [(c, re.compile(p, re.I), pol) for c, p, pol in INFLATION_RULES]

# All USD events tracked in UPCOMING + live signal feed
USD_HIGH_IMPACT = re.compile(
    r"\bcpi\b|\bppi\b|\bpce\b|consumer\s+price|producer\s+price|inflation|import\s+price|export\s+price|"
    r"ism.*price|employment\s+cost|unit\s+labor|average\s+hourly\s+earnings", re.I)

# =============================================================================
# LOGGING / TERMINAL COLOURS
# =============================================================================
log = logging.getLogger("cpi_sniper")
log.setLevel(logging.INFO)
_fh = RotatingFileHandler(LOG_FILE, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d  %(message)s", "%Y-%m-%d %H:%M:%S"))
log.addHandler(_fh)

if platform.system() == "Windows":
    os.system("")                                        # enable ANSI colours
ANSI = {"BUY": "\033[1;92m", "SELL": "\033[1;91m", "CHECK": "\033[1;93m",
        "NEUTRAL": "\033[1;97m", "END": "\033[0m"}


def now_str() -> str:
    return datetime.now().astimezone().strftime("%H:%M:%S.%f")[:-3]


# =============================================================================
# VALUE PARSING
# =============================================================================
_RANGE = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s*[-\u2013]\s*(\d+(?:\.\d+)?)\s*%?\s*$")
_NUM   = re.compile(r"([-+]?)\s*[$\u20ac\u00a3]?\s*([-+]?)(\d[\d,]*(?:\.\d+)?)\s*([KMBTkmbt])?")
_MULT  = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}


def parse_value(s: str) -> Optional[float]:
    """'223K' -> 223000, '-0.3%' -> -0.3, '$-67.4B' -> -6.74e10, '4.25-4.50%' -> 4.375"""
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


# =============================================================================
# CPI COMPONENT CLASSIFIER
# =============================================================================
def classify_cpi(name: str):
    """Return (key, weight, polarity, unit) if name is a CPI component, else None."""
    n = name.lower()
    # Try core patterns first (they are more specific)
    for key, rx, weight, pol, unit in CPI_COMPONENTS:
        if key.startswith("CORE") and rx.search(n):
            return key, weight, pol, unit
    # Then headline (make sure "core" is NOT in the name)
    for key, rx, weight, pol, unit in CPI_COMPONENTS:
        if key.startswith("HEAD") and rx.search(n) and "core" not in n:
            return key, weight, pol, unit
    return None


def classify_ppi(name: str):
    """Return (key, polarity) if name is a PPI event, else None."""
    n = name.lower()
    for key, rx, pol in PPI_PATTERNS:
        if key.startswith("PPI_CORE") and rx.search(n):
            return key, pol
    for key, rx, pol in PPI_PATTERNS:
        if key.startswith("PPI_HEAD") and rx.search(n) and "core" not in n:
            return key, pol
    return None


def classify_other(name: str):
    for cat, rx, pol in INFLATION_RULES:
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


def is_cpi_related(name: str, cur: str) -> bool:
    """Is this event CPI or inflation-factor related and USD?"""
    return cur == TARGET_CURRENCY and USD_HIGH_IMPACT.search(name) is not None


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
    action: str           # BUY / SELL / NEUTRAL / CHECK
    strength: str
    reason: str
    wall: str
    decide_us: float
    rtt_ms: float
    components: dict = field(default_factory=dict)


# =============================================================================
# COMPOSITE CPI SCORING ENGINE
# =============================================================================
class CpiComposite:
    """Collects CPI components and produces a composite score."""

    def __init__(self):
        self.components: dict[str, dict] = {}     # key -> {actual, forecast, surprise, ...}
        self.ppi_context: dict[str, dict] = {}    # key -> {actual, forecast, surprise}
        self.expected_keys: set[str] = set()      # scheduled CPI keys seen before release
        self.first_ts: float = 0.0
        self.signaled: bool = False
        self.signal_count: int = 0

    def add_cpi(self, key: str, actual: float, forecast: float, weight: float,
                polarity: int, unit: float, raw_actual: str, raw_forecast: str) -> bool:
        """Returns True if this is a newly seen or changed component value."""
        prev = self.components.get(key)
        if prev and abs(prev["actual"] - actual) < 1e-12 and abs(prev["forecast"] - forecast) < 1e-12:
            return False
        surprise = (actual - forecast) * polarity / unit if unit else 0.0
        self.components[key] = {
            "actual": actual, "forecast": forecast, "surprise": surprise,
            "weight": weight, "polarity": polarity,
            "raw_actual": raw_actual, "raw_forecast": raw_forecast,
        }
        if not self.first_ts:
            self.first_ts = time.monotonic()
        return True

    def add_ppi(self, key: str, actual: float, forecast: float, polarity: int):
        surprise = actual - forecast
        self.ppi_context[key] = {"actual": actual, "forecast": forecast,
                                 "surprise": surprise * polarity}

    def ready(self) -> bool:
        """True if all expected components arrived or the collection window has elapsed."""
        if not self.components:
            return False
        if len(self.components) >= 4:                    # all 4 CPI numbers
            return True
        if self.expected_keys and self.expected_keys.issubset(self.components.keys()):
            return True                                   # all scheduled components arrived!
        if time.monotonic() - self.first_ts >= COMPONENT_WINDOW:
            return True
        return False

    def score(self) -> tuple[str, str, str, str, dict]:
        """
        Returns (action, strength, reason, actual_summary, detail_dict).
        """
        if not self.components:
            return "CHECK", "", "No CPI components received", "", {}

        # ── Per-component weighted score ──
        weighted_sum = 0.0
        total_weight = 0.0
        directions = []
        details = {}

        for key in ("CORE_MM", "CORE_YY", "HEAD_MM", "HEAD_YY"):
            c = self.components.get(key)
            if c is None:
                continue
            weighted_sum += c["weight"] * c["surprise"]
            total_weight += c["weight"]
            directions.append(1 if c["surprise"] > 0 else -1 if c["surprise"] < 0 else 0)
            details[key] = {
                "actual": c["raw_actual"], "forecast": c["raw_forecast"],
                "surprise": c["surprise"], "weighted": c["weight"] * c["surprise"],
            }

        if total_weight == 0:
            return "CHECK", "", "Could not score (no forecasts?)", "", details

        raw_score = weighted_sum / total_weight

        # ── Cross-component agreement (weight 0.15) ──
        nonzero = [d for d in directions if d != 0]
        if nonzero and all(d == nonzero[0] for d in nonzero):
            agreement_mult = 1.25                        # all same direction
            agree_desc = "ALL AGREE"
        elif nonzero and any(d != nonzero[0] for d in nonzero):
            agreement_mult = 0.80                        # mixed signals
            agree_desc = "MIXED"
        else:
            agreement_mult = 1.0
            agree_desc = "IN-LINE"

        # ── PPI context (weight 0.10) ──
        ppi_dir = 0.0
        if self.ppi_context:
            ppi_avg = sum(v["surprise"] for v in self.ppi_context.values()) / len(self.ppi_context)
            ppi_dir = 1 if ppi_avg > 0 else -1 if ppi_avg < 0 else 0

        if ppi_dir and nonzero:
            cpi_dir = nonzero[0] if all(d == nonzero[0] for d in nonzero) else 0
            if ppi_dir == cpi_dir:
                ppi_mult = 1.10                          # PPI confirms CPI
                ppi_desc = "PPI CONFIRMS"
            elif cpi_dir and ppi_dir != cpi_dir:
                ppi_mult = 0.85                          # PPI contradicts
                ppi_desc = "PPI CONTRADICTS"
            else:
                ppi_mult = 1.0
                ppi_desc = "PPI MIXED"
        else:
            ppi_mult = 1.0
            ppi_desc = "NO PPI" if not self.ppi_context else "PPI NEUTRAL"

        composite = raw_score * agreement_mult * ppi_mult

        # ── Signal decision ──
        core_mm = self.components.get("CORE_MM")
        core_surprise_pct = abs(core_mm["surprise"] * 0.1) if core_mm else 0.0

        if abs(composite) < MIN_COMPOSITE:
            action = "NEUTRAL"
            strength = ""
        elif composite > 0:
            action = "SELL"
            strength = "STRONG" if abs(composite) >= STRONG_COMPOSITE or core_surprise_pct >= 0.2 else "MILD"
        else:
            action = "BUY"
            strength = "STRONG" if abs(composite) >= STRONG_COMPOSITE or core_surprise_pct >= 0.2 else "MILD"

        # ── Build reason string ──
        parts = []
        for key in ("CORE_MM", "CORE_YY", "HEAD_MM", "HEAD_YY"):
            c = self.components.get(key)
            if c:
                rel = ">" if c["surprise"] > 0 else "<" if c["surprise"] < 0 else "="
                parts.append(f"{key} {c['raw_actual']} {rel} F:{c['raw_forecast']} (s:{c['surprise']:+.2f})")
        reason_parts = " | ".join(parts)
        reason = (f"score {composite:+.3f}  [{agree_desc}×{agreement_mult}, {ppi_desc}×{ppi_mult:.2f}]  "
                  f"{reason_parts}")
        if action == "SELL":
            reason += "  =>  USD stronger  =>  SELL gold"
        elif action == "BUY":
            reason += "  =>  USD weaker  =>  BUY gold"
        else:
            reason += "  =>  in-line / mixed  =>  NO TRADE"

        # ── Actual summary ──
        actual_summary = " | ".join(
            f"{k}:{self.components[k]['raw_actual']}" for k in ("CORE_MM", "CORE_YY", "HEAD_MM", "HEAD_YY")
            if k in self.components)

        return action, strength, reason, actual_summary, details


# =============================================================================
# PARSERS (selectolax = very fast)
# =============================================================================
def _t(node) -> str:
    return node.text(strip=True).replace("\xa0", "").strip() if node is not None else ""


def parse_ff(body: bytes) -> Optional[list[Event]]:
    tree = HTMLParser(body)
    rows = tree.css("tr.calendar__row")
    if not rows:
        return None                                       # challenge page / layout change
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
        name = _t(row.css_first("span.calendar__event-title")) or _t(row.css_first("td.calendar__event"))
        cur  = _t(row.css_first("td.calendar__currency"))
        if cur != TARGET_CURRENCY:
            continue
        if not is_cpi_related(name, cur):
            continue
        out.append(Event("FF", eid, name, cur, last_time, imp,
                         _t(acell), _t(row.css_first("td.calendar__forecast")),
                         _t(row.css_first("td.calendar__previous")), hint))
    return out


def parse_te(body: bytes) -> Optional[list[Event]]:
    tree = HTMLParser(body)
    rows = tree.css("tr[data-id]")
    if not rows and tree.css_first(".calendar-table") is None and tree.css_first("#calendar") is None:
        return None                                       # challenge page / layout change
    out = []
    for row in rows:
        a = row.attributes
        name = a.get("data-event") or a.get("data-category") or _t(row.css_first("a.calendar-event"))
        if not name:
            continue
        if not is_cpi_related(name, TARGET_CURRENCY):
            continue
        fc = _t(row.css_first('[id="consensus"]')) or _t(row.css_first('[id="forecast"]'))
        out.append(Event("TE", a.get("data-id", ""), name, TARGET_CURRENCY,
                         _t(row.css_first("td")), "",
                         _t(row.css_first('[id="actual"]')), fc,
                         _t(row.css_first('[id="previous"]'))))
    return out


PARSERS = {"FF": parse_ff, "TE": parse_te}


# =============================================================================
# TERMINAL ALERTS
# =============================================================================
def _beep(action: str):
    def run():
        try:
            if platform.system() == "Windows":
                import winsound
                f = 1800 if action == "BUY" else 700 if action == "SELL" else 1200
                for _ in range(5):
                    winsound.Beep(f, 200)
            else:
                for _ in range(5):
                    sys.stdout.write("\a"); sys.stdout.flush(); time.sleep(0.2)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


def alert_terminal(sig: Signal):
    c, e = ANSI.get(sig.action, ""), ANSI["END"]
    print(f"\n{c}{'=' * 74}\n  {sig.action} XAUUSD   [{sig.source}] {sig.name}  {sig.strength}\n"
          f"  {sig.actual}\n"
          f"  {sig.reason}\n"
          f"  {sig.wall}   compute {sig.decide_us:.0f} µs   http rtt {sig.rtt_ms:.0f} ms\n"
          f"{'=' * 74}{e}\n", flush=True)
    log.info("SIGNAL %s | %s | %s | %s | %s | decide=%.0fus rtt=%.0fms",
             sig.action, sig.source, sig.name, sig.actual, sig.reason, sig.decide_us, sig.rtt_ms)
    if sig.action != "NEUTRAL":
        _beep(sig.action)


def decide_single(ev: Event, t_recv_ns: int, rtt_ms: float) -> Signal:
    """NFP-style single-event decision for non-CPI inflation drivers (PPI, PCE, Import, etc.)."""
    rule = classify_other(ev.name)
    a, f = parse_value(ev.actual), parse_value(ev.forecast)
    usd = None
    strength, why = "", ""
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
            why = "No rule for this event - decide manually"
        if pct is not None and usd:
            strength = "STRONG" if pct >= 10.0 else "MILD"
    elif ev.hint:
        usd = 1 if ev.hint == "better" else -1
        why = f"No numeric forecast - FF colour says '{ev.hint}'"
        strength = "LOW-CONF"
    else:
        why = "No forecast available - decide manually"

    if usd is None:
        action = "CHECK"
    elif usd == 0:
        action = "NEUTRAL"
    elif usd > 0:
        action, why = "SELL", why + "  =>  USD stronger  =>  SELL gold"
    else:
        action, why = "BUY", why + "  =>  USD weaker  =>  BUY gold"

    return Signal(canon_key(ev.name, rule), ev.src, ev.name, f"A:{ev.actual}  F:{ev.forecast}  P:{ev.previous}",
                  ev.forecast, ev.previous, action, strength, why, now_str(),
                  (time.perf_counter_ns() - t_recv_ns) / 1000.0, rtt_ms)


# =============================================================================
# ENGINE (thread-safe, collects components, scores composite)
# =============================================================================
class Engine:
    def __init__(self, out_q: queue.Queue, fire_existing: bool = False):
        self.lock = threading.Lock()
        self.q = out_q
        self.seen: dict = {}
        self.baselined: set = set()
        self.fired: dict = {}
        self.pending: dict[str, list[Event]] = {}
        self.fire_existing = fire_existing
        self.composite = CpiComposite()
        self._score_timer: Optional[threading.Timer] = None

    def _emit_single(self, sig: Signal):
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
        alert_terminal(sig)
        self.q.put(("signal", sig))

    def ingest(self, src: str, events: list[Event], t_recv_ns: int, rtt_ms: float):
        with self.lock:
            first = src not in self.baselined
            pend = []
            new_cpi = False
            for e in events:
                if e.actual:
                    k = (src, e.id)
                    if k in self.seen:
                        continue
                    self.seen[k] = e.actual
                    if first and not self.fire_existing:
                        continue                          # already released before start
                    # ── CPI component? ──
                    cpi = classify_cpi(e.name)
                    if cpi:
                        key, weight, pol, unit = cpi
                        a, f = parse_value(e.actual), parse_value(e.forecast)
                        if a is not None and f is not None:
                            if self.composite.add_cpi(key, a, f, weight, pol, unit, e.actual, e.forecast):
                                new_cpi = True
                                log.info("CPI COMPONENT %s: actual=%s forecast=%s src=%s", key, e.actual, e.forecast, src)
                            else:
                                self.q.put(("info", f"[{now_str()}] {src} CONFIRMS {key}: A:{e.actual} F:{e.forecast}"))
                        continue
                    # ── PPI event? (context + signal) ──
                    ppi = classify_ppi(e.name)
                    if ppi:
                        pkey, ppol = ppi
                        a, f = parse_value(e.actual), parse_value(e.forecast)
                        if a is not None and f is not None:
                            self.composite.add_ppi(pkey, a, f, ppol)
                            log.info("PPI CONTEXT %s: actual=%s forecast=%s src=%s", pkey, e.actual, e.forecast, src)
                        self._emit_single(decide_single(e, t_recv_ns, rtt_ms))
                        continue
                    # ── Other inflation factor (PCE, Import Prices, UoM Inflation Exp, ISM Prices, ECI, AHE) ──
                    if classify_other(e.name) is not None or is_cpi_related(e.name, e.cur):
                        self._emit_single(decide_single(e, t_recv_ns, rtt_ms))
                        continue
                else:
                    if is_cpi_related(e.name, e.cur):
                        pend.append(e)
                        cpi = classify_cpi(e.name)
                        if cpi and parse_value(e.forecast) is not None:
                            self.composite.expected_keys.add(cpi[0])
            self.pending[src] = pend
            self.baselined.add(src)

            # ── Trigger composite scoring ──
            if new_cpi:
                if self.composite.ready():
                    if self._score_timer is not None:
                        self._score_timer.cancel()
                        self._score_timer = None
                    self._fire_composite(src, t_recv_ns, rtt_ms)
                elif self._score_timer is None:
                    # start timer to wait for remaining components
                    self._score_timer = threading.Timer(
                        COMPONENT_WINDOW, self._timer_fire, args=(src, t_recv_ns, rtt_ms))
                    self._score_timer.daemon = True
                    self._score_timer.start()

            if len(self.seen) > 5000:
                self.seen.clear()

    def _timer_fire(self, src, t_recv_ns, rtt_ms):
        with self.lock:
            self._score_timer = None
            if self.composite.components and not self.composite.signaled:
                self._fire_composite(src, t_recv_ns, rtt_ms)

    def _fire_composite(self, src: str, t_recv_ns: int, rtt_ms: float):
        action, strength, reason, actual_summary, details = self.composite.score()
        is_update = self.composite.signaled
        self.composite.signaled = True
        self.composite.signal_count += 1

        sig = Signal(
            key=f"CPI|{'UPD' + str(self.composite.signal_count) if is_update else '1'}",
            source=src,
            name="CPI Composite" + (" UPDATE" if is_update else ""),
            actual=actual_summary,
            forecast=" | ".join(f"{k}:F:{details[k]['forecast']}" for k in details),
            previous="",
            action=action,
            strength=strength,
            reason=reason,
            wall=now_str(),
            decide_us=(time.perf_counter_ns() - t_recv_ns) / 1000.0,
            rtt_ms=rtt_ms,
            components=details,
        )
        alert_terminal(sig)
        self.q.put(("signal", sig))


# =============================================================================
# SOURCE STATE + WORKERS (identical to NFP core pattern)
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

    def ok(self, rtt):
        self.last_ok, self.last_rtt, self.backoff, self.last_msg = time.monotonic(), rtt, 0.0, "OK"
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
            return f"{name} LIVE {self.last_rtt:.0f}ms  req:{self.requests} err:{self.errors}", "#40ff70"
        return f"{name} {self.last_msg}  req:{self.requests} err:{self.errors}", "#ffd400"


def make_session(src: str):
    kw = {}
    if IMPERSONATE:
        kw["impersonate"] = "chrome"
        if PROXY:
            kw["proxies"] = {"http": PROXY, "https": PROXY}
        s = http.Session(**kw)
    else:
        s = http.Session()
        if PROXY:
            s.proxies = {"http": PROXY, "https": PROXY}
    return s


class Worker(threading.Thread):
    def __init__(self, src, idx, n, engine, state, stop):
        super().__init__(daemon=True, name=f"{src}-{idx}")
        self.src, self.idx, self.n = src, idx, n
        self.engine, self.state, self.stop_ev = engine, state, stop
        cfg = SOURCES[src]
        self.url = cfg["url"]
        self.headers = {"Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-US,en;q=0.9",
                        "Cache-Control": "no-cache", "Pragma": "no-cache"}
        ck = os.environ.get(cfg["cookie_env"])
        if ck:
            self.headers["Cookie"] = ck
        self.parser = PARSERS[src]

    def run(self):
        sess = make_session(self.src)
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
                    self.poll(sess)
                except Exception as exc:
                    self.state.fail(f"{type(exc).__name__}")
                    try:
                        sess = make_session(self.src)
                    except Exception:
                        pass
        finally:
            self.state.workers -= 1

    def poll(self, sess):
        st = self.state
        t0 = time.perf_counter_ns()
        r = sess.get(self.url, headers=self.headers, timeout=REQ_TIMEOUT)
        t1 = time.perf_counter_ns()
        rtt = (t1 - t0) / 1e6
        if r.status_code in (403, 429, 503):
            st.fail(f"HTTP {r.status_code}", hard=True); return
        if r.status_code != 200:
            st.fail(f"HTTP {r.status_code}"); return
        body = r.content
        h = zlib.crc32(body)
        if h == st.last_hash:
            st.ok(rtt); return
        events = self.parser(body)
        if events is None:
            st.fail("0 rows parsed (challenge page / layout change)", hard=True)
            return
        st.last_hash = h
        st.ok(rtt)
        self.engine.ingest(self.src, events, t1, rtt)


# =============================================================================
# GUI (Tkinter)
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
        root.title("XAUUSD CPI SNIPER")
        root.configure(bg="black")
        root.geometry("1280x860")
        if fullscreen:
            root.attributes("-fullscreen", True)
        root.bind("<F11>", lambda e: root.attributes("-fullscreen", not root.attributes("-fullscreen")))
        root.bind("<Escape>", lambda e: (root.attributes("-fullscreen", False), self.ack()))
        root.bind("<space>", lambda e: self.ack())

        # ── Top bar: sources + clock ──
        bar = tk.Frame(root, bg="black")
        bar.pack(fill="x")
        self.clock = tk.Label(bar, fg="#88aacc", bg="black", font=("Consolas", 14, "bold"))
        self.clock.pack(side="right", padx=10)
        self.src_lbl = {}
        for name in states:
            lb = tk.Label(bar, fg="#ffd400", bg="black", font=("Consolas", 13, "bold"))
            lb.pack(side="left", padx=10)
            self.src_lbl[name] = lb

        # ── Title label ──
        self.title_lbl = tk.Label(root, text="CPI SNIPER", fg="#ff8800", bg="black",
                                  font=("Consolas", 16, "bold"))
        self.title_lbl.pack(fill="x")

        # ── Big BUY / SELL label ──
        self.big = tk.Label(root, text="WAITING FOR CPI DATA", fg="#2a2a2a", bg="black",
                            font=("Helvetica", -100, "bold"))
        self.big.pack(fill="both", expand=True)
        self.big.bind("<Configure>", lambda e: self.fit())
        self.big.bind("<Button-1>", lambda e: self.ack())

        # ── Component detail panel ──
        self.comp_frame = tk.Frame(root, bg="#0a0a0a")
        self.comp_frame.pack(fill="x", padx=10)
        self.comp_labels = {}
        for key in ("CORE_MM", "CORE_YY", "HEAD_MM", "HEAD_YY"):
            lbl = tk.Label(self.comp_frame, text=f"{key}: waiting...",
                           fg="#555555", bg="#0a0a0a", font=("Consolas", 14, "bold"), anchor="w")
            lbl.pack(fill="x", padx=5, pady=1)
            self.comp_labels[key] = lbl

        # ── Detail and reason ──
        self.detail = tk.Label(root, text="", fg="white", bg="black", font=("Helvetica", -26, "bold"),
                               wraplength=1200)
        self.detail.pack(fill="x")
        self.meta = tk.Label(root, text="", fg="#888888", bg="black", font=("Consolas", 12))
        self.meta.pack(fill="x")

        # ── Upcoming events ──
        self.upc = tk.Label(root, text="", fg="#ffb000", bg="black", font=("Consolas", 13),
                            justify="left", anchor="w")
        self.upc.pack(fill="x", padx=10, pady=4)

        # ── Log box ──
        self.logbox = tk.Text(root, height=7, bg="#0a0a0a", fg="#cccccc", font=("Consolas", 11),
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
        self.big.config(text="WAITING FOR CPI DATA", fg="#2a2a2a"); self.fit()

    def show(self, sig: Signal):
        col = self.COL[sig.action]
        self.cur = col
        self.on = True
        self.flash_until = time.monotonic() + FLASH_SECONDS
        self.big.config(text=self.TXT[sig.action], fg=col); self.fit()
        self.detail.config(text=f"[{sig.source}] {sig.name}  {sig.strength}", fg=col)
        self.meta.config(text=f"{sig.actual}\n{sig.reason}\n"
                              f"{sig.wall}   compute {sig.decide_us:.0f} µs   rtt {sig.rtt_ms:.0f} ms")
        # Update component labels when composite details are present
        if sig.components:
            for key, lbl in self.comp_labels.items():
                d = sig.components.get(key)
                if d:
                    s = d["surprise"]
                    scol = "#ff3030" if s > 0 else "#00ff00" if s < 0 else "#ffffff"
                    txt = f"{key}: A:{d['actual']}  F:{d['forecast']}  surprise:{s:+.2f}"
                    lbl.config(text=txt, fg=scol)
                else:
                    lbl.config(text=f"{key}: — not received —", fg="#444444")
        self.logline(f"[{sig.wall}] {sig.action:<7} {sig.source} {sig.name}  {sig.actual} {sig.strength}", sig.action)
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
            # Upcoming CPI / inflation events (no actual yet)
            p = self.engine.pending.get("FF") or self.engine.pending.get("TE") or []
            lines = ["UPCOMING (waiting for Actual):"]
            for e in p[:6]:
                lines.append(f"  {e.time:>8}  {e.name[:50]:<50} F:{e.forecast or '-':>8}  P:{e.previous or '-':>8}")
            if not p:
                lines.append("  (none pending right now)")
            self.upc.config(text="\n".join(lines))
            # Show PPI context if available
            comp = self.engine.composite
            if comp.ppi_context and not comp.signaled:
                ppi_txt = "  PPI CONTEXT: " + " | ".join(
                    f"{k}: surp={v['surprise']:+.2f}" for k, v in comp.ppi_context.items())
                self.title_lbl.config(text="CPI SNIPER  " + ppi_txt)
        finally:
            self.root.after(250, self.tick)


# =============================================================================
# MAIN
# =============================================================================
def main():
    global POLL_INTERVAL, WORKERS_PER_SRC, MIN_COMPOSITE, STRONG_COMPOSITE
    ap = argparse.ArgumentParser(description="XAUUSD CPI Sniper — composite CPI signal")
    ap.add_argument("--no-gui", action="store_true")
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--test", action="store_true", help="inject fake CPI release to test screen/sound")
    ap.add_argument("--fire-existing", action="store_true",
                    help="also signal on Actuals already released when script started")
    ap.add_argument("--interval", type=float, default=POLL_INTERVAL)
    ap.add_argument("--workers", type=int, default=WORKERS_PER_SRC)
    ap.add_argument("--threshold", type=float, default=MIN_COMPOSITE,
                    help="min |composite| for a trade signal (default 0.30)")
    ap.add_argument("--strong", type=float, default=STRONG_COMPOSITE,
                    help="|composite| for STRONG label (default 0.80)")
    args = ap.parse_args()
    POLL_INTERVAL, WORKERS_PER_SRC = max(0.2, args.interval), max(1, args.workers)
    MIN_COMPOSITE, STRONG_COMPOSITE = args.threshold, args.strong

    q: queue.Queue = queue.Queue()
    engine = Engine(q, fire_existing=args.fire_existing)
    states = {n: SourceState() for n in SOURCES}
    stop = threading.Event()
    workers: dict[tuple, Worker] = {}

    def spawn(src, i):
        w = Worker(src, i, WORKERS_PER_SRC, engine, states[src], stop)
        workers[(src, i)] = w
        w.start()

    for src in SOURCES:
        for i in range(WORKERS_PER_SRC):
            spawn(src, i)

    def watchdog():
        while not stop.wait(5):
            for (src, i), w in list(workers.items()):
                if not w.is_alive():
                    log.info("WATCHDOG restarting %s-%d", src, i)
                    spawn(src, i)
    threading.Thread(target=watchdog, daemon=True).start()

    if args.test:
        def fake():
            time.sleep(2)
            with engine.lock:
                engine.baselined.add("TEST")
            # Simulate all 4 CPI components releasing together
            fake_events = [
                Event("TEST", "t1", "Core CPI m/m", "USD", "08:30", "High", "0.4%", "0.3%", "0.3%"),
                Event("TEST", "t2", "Core CPI y/y", "USD", "08:30", "High", "3.5%", "3.4%", "3.3%"),
                Event("TEST", "t3", "CPI m/m",      "USD", "08:30", "High", "0.3%", "0.2%", "0.2%"),
                Event("TEST", "t4", "CPI y/y",      "USD", "08:30", "High", "3.2%", "3.1%", "3.0%"),
            ]
            engine.ingest("TEST", fake_events, time.perf_counter_ns(), 0.0)
        threading.Thread(target=fake, daemon=True).start()

    log.info("CPI SNIPER STARTED  interval=%.2fs workers/src=%d impersonate=%s proxy=%s",
             POLL_INTERVAL, WORKERS_PER_SRC, IMPERSONATE, bool(PROXY))
    print(f"XAUUSD CPI SNIPER running — polling {', '.join(SOURCES)} every {POLL_INTERVAL}s "
          f"({WORKERS_PER_SRC} staggered threads each).")
    print(f"Composite thresholds: trade |score| >= {MIN_COMPOSITE}, STRONG >= {STRONG_COMPOSITE}")
    print("Watching for: Core CPI m/m (30%), Core CPI y/y (15%), CPI m/m (20%), CPI y/y (10%)")
    print("               + cross-component agreement (15%) + PPI context (10%)")
    print("Ctrl+C to quit.\n")
    if not IMPERSONATE:
        print("WARNING: curl_cffi not installed — Cloudflare may block. pip install curl_cffi")

    use_gui = not args.no_gui
    tk = None
    if use_gui:
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as exc:
            print(f"GUI unavailable ({exc}); falling back to terminal mode.")
            use_gui = False
    try:
        if use_gui:
            GUI(tk, root, q, states, engine, args.fullscreen)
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
                    parts = [st.describe(n)[0] for n, st in states.items()]
                    comp = engine.composite
                    cpi_parts = f"  CPI components: {len(comp.components)}/4"
                    ppi_parts = f"  PPI context: {len(comp.ppi_context)} events"
                    print(f"  status: {' | '.join(parts)}{cpi_parts}{ppi_parts}", flush=True)
    finally:
        stop.set()


if __name__ == "__main__":
    while True:                                            # 24/7 supervisor: never die
        try:
            main()
            break
        except KeyboardInterrupt:
            break
        except Exception:
            log.exception("CRASH — restarting in 3s")
            print("Crashed, restarting in 3 s (see log).")
            time.sleep(3)