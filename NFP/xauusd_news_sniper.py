#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
XAUUSD NEWS SNIPER
==================
Live economic-calendar watcher (Forex Factory + Trading Economics) that tells you
BUY or SELL XAUUSD the instant a USD "Actual" number is published.

INSTALL (once):
    pip install curl_cffi selectolax

RUN:
    python xauusd_news_sniper.py                 # GUI, flashing big BUY / SELL
    python xauusd_news_sniper.py --fullscreen    # GUI fullscreen (F11 toggles)
    python xauusd_news_sniper.py --no-gui        # terminal only (VPS / headless)
    python xauusd_news_sniper.py --test          # fires ONE fake release so you can
                                                 # check the screen/sound. Not used in live mode.

HOW IT WORKS
    * Each source (FF, TE) is polled by N staggered worker threads, so a fresh request
      leaves every POLL_INTERVAL (1 s) even when a single request takes 300-800 ms.
    * Persistent keep-alive connections + Chrome TLS fingerprint (curl_cffi) + fast HTML
      parser (selectolax) + "page unchanged" CRC shortcut = minimum latency per poll.
    * First source to show an Actual wins; the other source is shown as CONFIRM/CONFLICT.
    * Decision: Actual vs Forecast, per-event polarity table -> USD stronger = SELL gold,
      USD weaker = BUY gold.
    * Runs forever: workers are watched and restarted, whole app auto-restarts on a crash,
      back-off on 403/429 so you are not banned, everything logged to xauusd_news.log.

OPTIONAL ENV VARS
    NEWS_PROXY   e.g. http://user:pass@host:port   (use a clean/residential IP if blocked)
    FF_COOKIE    paste your browser Cookie header (incl. cf_clearance) if Cloudflare blocks FF
    TE_COOKIE    same for Trading Economics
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
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import Optional

try:
    from curl_cffi import requests as http
    IMPERSONATE = True
except ImportError:                                  # works, but Cloudflare will block more often
    import requests as http                         # type: ignore
    IMPERSONATE = False

try:
    from selectolax.lexbor import LexborHTMLParser as HTMLParser     # selectolax >= 0.3.x / 1.x
except ImportError:
    try:
        from selectolax.parser import HTMLParser                      # very old selectolax
    except ImportError:
        sys.exit("Missing dependency.  Run:  pip install curl_cffi selectolax")

# =============================================================================
# CONFIG
# =============================================================================
POLL_INTERVAL = 1.0          # seconds between request launches, PER SOURCE
WORKERS_PER_SRC = 3          # staggered threads per source (hides slow responses)
REQ_TIMEOUT = 4.0            # seconds
TARGET_CURRENCY = "USD"
DEDUPE_WINDOW = 900          # s: same event from the 2nd source inside this = confirm, not new signal
MIN_SURPRISE_PCT = 0.0       # |actual-forecast| below this % of forecast => "NO TRADE"
STRONG_SURPRISE_PCT = 10.0   # label STRONG above this %
FLASH_SECONDS = 60           # flash duration, then solid colour until next signal / click
FLASH_MS = 300
LOG_FILE = "xauusd_news.log"
PROXY = os.environ.get("NEWS_PROXY")

SOURCES = {
    "FF": dict(url="https://www.forexfactory.com/calendar?day=today", cookie_env="FF_COOKIE"),
    "TE": dict(url="https://tradingeconomics.com/united-states/calendar", cookie_env="TE_COOKIE"),
}

# (category, regex, polarity)  polarity +1 = higher-than-forecast is USD-BULLISH (=> SELL gold)
#                              polarity -1 = higher-than-forecast is USD-BEARISH (=> BUY gold)
RULES = [
    ("ADP",     r"\badp\b", +1),
    ("NFP",     r"non.?farm\s*(employment|payrolls?)|\bnfp\b", +1),
    ("UNEMP",   r"unemployment rate", -1),
    ("CLAIMS",  r"jobless claims|unemployment claims", -1),
    ("AHE",     r"average hourly earnings|avg hourly earnings", +1),
    ("CPI",     r"\bcpi\b|consumer price|inflation rate", +1),
    ("PPI",     r"\bppi\b|producer price", +1),
    ("PCE",     r"\bpce\b", +1),
    ("INCOME",  r"personal income|personal spending", +1),
    ("RETAIL",  r"retail sales|retail control", +1),
    ("GDP",     r"\bgdp\b", +1),
    ("PMI",     r"\bism\b|\bpmi\b", +1),
    ("REGFED",  r"philly fed|philadelphia fed|empire state|richmond fed|kansas city fed|dallas fed", +1),
    ("CONF",    r"consumer confidence|consumer sentiment|michigan", +1),
    ("JOLTS",   r"jolts|job openings", +1),
    ("DURABLE", r"durable goods", +1),
    ("IP",      r"industrial production|factory orders|capacity utilization", +1),
    ("HOUSING", r"housing starts|building permits|(existing|new|pending) home sales", +1),
    ("FED",     r"interest rate decision|federal funds rate|fed funds", +1),
    ("TRADE",   r"trade balance", +1),
    ("ECI",     r"employment cost index|unit labor costs|productivity", +1),
]
RULES = [(c, re.compile(p, re.I), pol) for c, p, pol in RULES]

# =============================================================================
# LOGGING / TERMINAL COLOURS
# =============================================================================
log = logging.getLogger("sniper")
log.setLevel(logging.INFO)
_fh = RotatingFileHandler(LOG_FILE, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d  %(message)s", "%Y-%m-%d %H:%M:%S"))
log.addHandler(_fh)

if platform.system() == "Windows":
    os.system("")                                    # enable ANSI colours in cmd/PowerShell
ANSI = {"BUY": "\033[1;92m", "SELL": "\033[1;91m", "CHECK": "\033[1;93m",
        "NEUTRAL": "\033[1;97m", "END": "\033[0m"}


def now_str() -> str:
    return datetime.now().astimezone().strftime("%H:%M:%S.%f")[:-3]


# =============================================================================
# VALUE PARSING / DECISION LOGIC
# =============================================================================
_RANGE = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s*[-\u2013]\s*(\d+(?:\.\d+)?)\s*%?\s*$")
_NUM = re.compile(r"([-+]?)\s*[$\u20ac\u00a3]?\s*([-+]?)(\d[\d,]*(?:\.\d+)?)\s*([KMBTkmbt])?")
_MULT = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}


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


def classify(name: str):
    for cat, rx, pol in RULES:
        if rx.search(name):
            return cat, pol
    return None


def canon_key(name: str, rule) -> str:
    """Same release reported by FF and TE (different wording) -> same key."""
    n = name.lower()
    if rule is None:
        return re.sub(r"[^a-z0-9]+", " ", n).strip()
    cat = rule[0]
    core = "core" if "core" in n else ""
    if re.search(r"\bm/m\b|\bmom\b", n):
        per = "mm"
    elif re.search(r"\by/y\b|\byoy\b", n):
        per = "yy"
    elif re.search(r"\bq/q\b|\bqoq\b", n):
        per = "qq"
    else:
        per = ""
    extra = ("cont" if "continu" in n else "") + ("4w" if re.search(r"4.?week", n) else "")
    stage = "1" if re.search(r"adv|prelim|flash|1st", n) else "2" if re.search(r"second|2nd|revis", n) \
        else "3" if re.search(r"final|third|3rd", n) else ""
    return f"{cat}|{core}|{per}|{extra}|{stage}"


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
    hint: str = ""           # FF 'better' / 'worse' colour


@dataclass
class Signal:
    key: str
    source: str
    name: str
    actual: str
    forecast: str
    previous: str
    action: str              # BUY / SELL / NEUTRAL / CHECK
    strength: str
    reason: str
    wall: str
    decide_us: float
    rtt_ms: float


def decide(ev: Event, t_recv_ns: int, rtt_ms: float) -> Signal:
    rule = classify(ev.name)
    a, f = parse_value(ev.actual), parse_value(ev.forecast)
    usd = None            # +1 USD stronger, -1 USD weaker, 0 in line
    strength, why = "", ""
    if a is not None and f is not None:
        diff = a - f
        pct = abs(diff) / abs(f) * 100 if f else None
        if abs(diff) < 1e-12 or (pct is not None and pct < MIN_SURPRISE_PCT):
            usd, why = 0, f"Actual {ev.actual} ~ Forecast {ev.forecast}: in line"
        elif rule:
            usd = (1 if diff > 0 else -1) * rule[1]
            rel = ">" if diff > 0 else "<"
            why = f"Actual {ev.actual} {rel} Forecast {ev.forecast}"
            if pct is not None:
                why += f" ({diff / abs(f) * 100:+.1f}%)"
        elif ev.hint:
            usd = 1 if ev.hint == "better" else -1
            why = f"No rule for this event - FF colour says '{ev.hint}' vs forecast"
        else:
            why = "No rule for this event - decide manually"
        if pct is not None and usd:
            strength = "STRONG" if pct >= STRONG_SURPRISE_PCT else "MILD"
    elif ev.hint:                                    # forecast missing but FF coloured it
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

    return Signal(canon_key(ev.name, rule), ev.src, ev.name, ev.actual, ev.forecast, ev.previous,
                  action, strength, why, now_str(), (time.perf_counter_ns() - t_recv_ns) / 1000.0, rtt_ms)


# =============================================================================
# PARSERS  (selectolax = very fast)
# =============================================================================
def _t(node) -> str:
    return node.text(strip=True).replace("\xa0", "").strip() if node is not None else ""


def parse_ff(body: bytes) -> list[Event]:
    tree = HTMLParser(body)
    out, last_time = [], ""
    for row in tree.css("tr.calendar__row"):
        eid = row.attributes.get("data-event-id")
        if not eid:
            continue                                   # day-breaker rows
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
                    hint = "better"
                    break
                if "worse" in cls:
                    hint = "worse"
                    break
        out.append(Event("FF", eid,
                         _t(row.css_first("span.calendar__event-title")) or _t(row.css_first("td.calendar__event")),
                         _t(row.css_first("td.calendar__currency")), last_time, imp,
                         _t(acell), _t(row.css_first("td.calendar__forecast")),
                         _t(row.css_first("td.calendar__previous")), hint))
    return out


def parse_te(body: bytes) -> list[Event]:
    tree = HTMLParser(body)
    out = []
    for row in tree.css("tr[data-id]"):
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
# ALERTS (sound + terminal) - fired immediately from the detecting thread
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
                    sys.stdout.write("\a")
                    sys.stdout.flush()
                    time.sleep(0.25)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


def alert_now(sig: Signal):
    c, e = ANSI.get(sig.action, ""), ANSI["END"]
    print(f"\n{c}{'=' * 70}\n  {sig.action} XAUUSD   [{sig.source}] {sig.name}\n"
          f"  Actual {sig.actual} | Forecast {sig.forecast} | Previous {sig.previous}  {sig.strength}\n"
          f"  {sig.reason}\n  {sig.wall}   data->decision {sig.decide_us:.0f} us   http rtt {sig.rtt_ms:.0f} ms\n"
          f"{'=' * 70}{e}\n", flush=True)
    log.info("SIGNAL %s | %s | %s | A=%s F=%s P=%s | %s | decide=%.0fus rtt=%.0fms",
             sig.action, sig.source, sig.name, sig.actual, sig.forecast, sig.previous,
             sig.reason, sig.decide_us, sig.rtt_ms)
    if sig.action != "NEUTRAL":
        _beep(sig.action)


# =============================================================================
# ENGINE  (thread-safe event store, dedupe, source race)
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

    @staticmethod
    def relevant(e: Event) -> bool:
        if e.cur != TARGET_CURRENCY:
            return False
        return classify(e.name) is not None or (e.src == "FF" and e.impact in ("High", "Medium"))

    def ingest(self, src: str, events: list[Event], t_recv_ns: int, rtt_ms: float):
        with self.lock:
            first = src not in self.baselined
            pend = []
            for e in events:
                if e.actual:
                    k = (src, e.id)
                    if k in self.seen:
                        continue
                    self.seen[k] = e.actual
                    if first and not self.fire_existing:
                        continue                       # already released before we started
                    if self.relevant(e):
                        self._emit(decide(e, t_recv_ns, rtt_ms))
                elif self.relevant(e):
                    pend.append(e)
            self.pending[src] = pend
            self.baselined.add(src)
            if len(self.seen) > 5000:
                self.seen.clear()

    def _emit(self, sig: Signal):
        now = time.monotonic()
        prev = self.fired.get(sig.key)
        if prev and now - prev[0] < DEDUPE_WINDOW:
            lag = (now - prev[0]) * 1000
            if prev[2] == sig.action:
                msg = f"[{sig.wall}] {sig.source} CONFIRMS {sig.action} ({sig.name}) +{lag:.0f} ms after {prev[1]}"
                self.q.put(("info", msg))
            else:
                msg = (f"[{sig.wall}] !!! CONFLICT: {sig.source} says {sig.action} but {prev[1]} said "
                       f"{prev[2]} for {sig.name} (A={sig.actual} F={sig.forecast})")
                self.q.put(("conflict", msg))
            log.info(msg)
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
        nxt = time.monotonic() + self.idx * POLL_INTERVAL      # stagger => one launch per POLL_INTERVAL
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
                except Exception as exc:                        # network hiccup etc. -> fresh session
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
            st.fail(f"HTTP {r.status_code}", hard=True)
            return
        if r.status_code != 200:
            st.fail(f"HTTP {r.status_code}")
            return
        body = r.content
        h = zlib.crc32(body)
        if h == st.last_hash:                                   # page unchanged -> nothing to parse
            st.ok(rtt)
            return
        events = self.parser(body)
        if not events:
            st.fail("0 rows parsed (challenge page / layout change)", hard=True)
            return
        st.last_hash = h
        st.ok(rtt)
        self.engine.ingest(self.src, events, t1, rtt)


# =============================================================================
# GUI (Tkinter, standard library)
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
        root.title("XAUUSD NEWS SNIPER")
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

        self.big = tk.Label(root, text="WAITING FOR NEWS", fg="#2a2a2a", bg="black",
                            font=("Helvetica", -120, "bold"))
        self.big.pack(fill="both", expand=True)
        self.big.bind("<Configure>", lambda e: self.fit())
        self.big.bind("<Button-1>", lambda e: self.ack())
        self.detail = tk.Label(root, text="", fg="white", bg="black", font=("Helvetica", -30, "bold"),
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
        self.big.config(text="WAITING FOR NEWS", fg="#2a2a2a")
        self.fit()

    def show(self, sig: Signal):
        col = self.COL[sig.action]
        self.cur = col
        self.on = True
        self.flash_until = time.monotonic() + FLASH_SECONDS
        self.big.config(text=self.TXT[sig.action], fg=col)
        self.fit()
        self.detail.config(text=f"[{sig.source}] {sig.name}", fg=col)
        self.meta.config(text=f"Actual {sig.actual}   Forecast {sig.forecast}   Previous {sig.previous}   "
                              f"{sig.strength}\n{sig.reason}\n{sig.wall}   data->decision {sig.decide_us:.0f} us"
                              f"   http rtt {sig.rtt_ms:.0f} ms")
        self.logline(f"[{sig.wall}] {sig.action:<7} {sig.source} {sig.name}  A:{sig.actual} F:{sig.forecast} "
                     f"P:{sig.previous} {sig.strength}", sig.action)
        try:                                                    # pop window to front
            self.root.deiconify()
            self.root.lift()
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
            for e in p[:5]:
                lines.append(f"  {e.time:>8}  {e.name[:44]:<44} F:{e.forecast or '-':>8}  P:{e.previous or '-':>8}")
            self.upc.config(text="\n".join(lines))
        finally:
            self.root.after(250, self.tick)


# =============================================================================
# MAIN
# =============================================================================
def main():
    global POLL_INTERVAL, WORKERS_PER_SRC
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-gui", action="store_true")
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--test", action="store_true", help="inject one fake release to test screen + sound")
    ap.add_argument("--fire-existing", action="store_true",
                    help="also signal on Actuals that were already out when the script started")
    ap.add_argument("--interval", type=float, default=POLL_INTERVAL)
    ap.add_argument("--workers", type=int, default=WORKERS_PER_SRC)
    args = ap.parse_args()
    POLL_INTERVAL, WORKERS_PER_SRC = max(0.2, args.interval), max(1, args.workers)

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

    def watchdog():                                              # restart dead workers
        while not stop.wait(5):
            for (src, i), w in list(workers.items()):
                if not w.is_alive():
                    log.info("WATCHDOG restarting %s-%d", src, i)
                    spawn(src, i)
    threading.Thread(target=watchdog, daemon=True).start()

    if args.test:
        def fake():
            time.sleep(3)
            ev = Event("TEST", "t1", "Non-Farm Employment Change", "USD", "now", "High", "250K", "180K", "175K")
            engine._emit(decide(ev, time.perf_counter_ns(), 0.0))
        threading.Thread(target=fake, daemon=True).start()

    log.info("STARTED  interval=%.2fs workers/src=%d impersonate=%s proxy=%s",
             POLL_INTERVAL, WORKERS_PER_SRC, IMPERSONATE, bool(PROXY))
    print(f"XAUUSD NEWS SNIPER running - polling {', '.join(SOURCES)} every {POLL_INTERVAL}s "
          f"({WORKERS_PER_SRC} staggered threads each). Ctrl+C to quit.")
    if not IMPERSONATE:
        print("WARNING: curl_cffi not installed - Cloudflare will probably block you. pip install curl_cffi")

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
                    print("  status: " + " | ".join(st.describe(n)[0] for n, st in states.items()), flush=True)
    finally:
        stop.set()


if __name__ == "__main__":
    while True:                                                   # 24/7 supervisor: never die
        try:
            main()
            break
        except KeyboardInterrupt:
            break
        except Exception:
            log.exception("CRASH - restarting in 3s")
            print("Crashed, restarting in 3 s (see log).")
            time.sleep(3)