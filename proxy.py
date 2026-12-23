"""proxy.py — Proxy parsing, Netflix-compatible testing & rotating ProxyPool."""

import contextlib
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
import urllib3

try:
    from curl_cffi import requests as cffi_requests
    HAS_CURL = True
except ImportError:
    cffi_requests = None
    HAS_CURL = False

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

PROXY_TEST_URLS = [
    "https://www.netflix.com/account/membership",
    "https://www.netflix.com/account",
]
PROXY_TIMEOUT = 12
PROXY_COOLDOWN = 120
PROXY_TEST_PARALLEL = 60

_TEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def parse_proxy(p: str):
    p = (p or "").strip()
    if not p or any(ch.isspace() for ch in p):
        return None
    if "://" in p:
        scheme, rest = p.split("://", 1)
        scheme = scheme.lower()
        if scheme == "socks5":
            p = f"socks5h://{rest}"
        elif scheme == "socks4":
            p = f"socks4a://{rest}"
        return {"http": p, "https": p}
    if "@" in p:
        u = f"http://{p}"
        return {"http": u, "https": u}
    parts = p.split(":")
    if len(parts) == 2 and parts[1].isdigit():
        u = f"http://{parts[0]}:{parts[1]}"
        return {"http": u, "https": u}
    if len(parts) == 4:
        host, port, user, password = parts
        u = f"http://{user}:{password}@{host}:{port}"
        return {"http": u, "https": u}
    return None


def parse_proxies_from_text(text: str) -> list:
    out, seen = [], set()
    for token in re.split(r"[\s,]+", (text or "").strip()):
        p = token.strip()
        if p and p not in seen and parse_proxy(p):
            seen.add(p)
            out.append(p)
    return out


def is_proxy_list_text(text: str) -> bool:
    text = (text or "").strip()
    if not text:
        return False
    low = text.lower()
    if "netflixid" in low or "nfvdid" in low or "securenetflixid" in low:
        return False
    tokens = [t for t in re.split(r"[\s,]+", text) if t]
    if not tokens:
        return False
    good = sum(1 for t in tokens if parse_proxy(t))
    return good >= 1 and good >= int(len(tokens) * 0.6)


def _make_test_session():
    if HAS_CURL:
        s = cffi_requests.Session(impersonate="chrome124")
    else:
        s = requests.Session()
    s.trust_env = False
    s.headers.update(_TEST_HEADERS)
    return s


def check_proxy(proxy_str: str):
    """Returns (ok, msg, latency_ms). Alive only if Netflix account page loads."""
    proxy = parse_proxy(proxy_str)
    if not proxy:
        return False, "invalid_format", 0.0

    last_msg = "dead"
    for url in PROXY_TEST_URLS:
        try:
            t0 = time.time()
            s = _make_test_session()
            r = s.get(
                url,
                proxies=proxy,
                timeout=PROXY_TIMEOUT,
                verify=False,
                allow_redirects=True,
            )
            elapsed = (time.time() - t0) * 1000
            with contextlib.suppress(Exception):
                s.close()

            final_url = str(getattr(r, "url", "") or "").lower()
            body = r.text or ""

            if r.status_code in (403, 407, 429):
                last_msg = f"HTTP {r.status_code}"
                continue

            if r.status_code == 200 and "netflix.com" in final_url and len(body) > 500:
                return True, "OK", elapsed

            last_msg = f"HTTP {r.status_code}"
        except Exception as e:
            last_msg = type(e).__name__
            continue
    return False, last_msg, 0.0


def test_proxies_parallel(proxies, progress_cb=None, stop_event=None):
    """Returns list of (proxy, latency_ms) alive.
    progress_cb(done, total, alive, dead, last_msg) called after each test."""
    if not proxies:
        return []

    total = len(proxies)
    workers = min(PROXY_TEST_PARALLEL, max(4, total))
    working = []
    lock = threading.Lock()
    state = {"done": 0, "alive": 0, "dead": 0, "last_msg": "starting…"}

    def test_one(p):
        if stop_event and stop_event.is_set():
            return None
        ok, msg, elapsed = check_proxy(p)
        with lock:
            state["done"] += 1
            if ok:
                state["alive"] += 1
                working.append((p, elapsed))
                state["last_msg"] = f"{p} → OK ({elapsed:.0f}ms)"
            else:
                state["dead"] += 1
                state["last_msg"] = f"{p} → {msg}"
            if progress_cb:
                try:
                    progress_cb(
                        state["done"], total,
                        state["alive"], state["dead"],
                        state["last_msg"],
                    )
                except Exception:
                    pass
        return (p, elapsed) if ok else None

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(test_one, proxies))
    return working


class ProxyPool:
    def __init__(self):
        self._proxies = []
        self._cooldowns = {}
        self._lock = threading.Lock()
        self.killed_count = 0
        self.initial_total = 0

    def set_working(self, working_list):
        with self._lock:
            self._proxies = [{"url": p, "latency": l} for p, l in working_list]
            self._proxies.sort(key=lambda x: x["latency"])
            self.initial_total = len(self._proxies)
            self._cooldowns.clear()
            self.killed_count = 0

    def add_working(self, working_list):
        with self._lock:
            existing = {p["url"]: p for p in self._proxies}
            for p, l in working_list:
                existing[p] = {"url": p, "latency": l}
            self._proxies = sorted(existing.values(), key=lambda x: x["latency"])
            self.initial_total = len(self._proxies)
            self._cooldowns.clear()
            self.killed_count = 0

    def get(self):
        with self._lock:
            now = time.time()
            alive = [
                p["url"] for p in self._proxies
                if now > self._cooldowns.get(p["url"], 0)
            ]
            if alive:
                return random.choice(alive)
            return None

    def kill(self, proxy_str: str):
        with self._lock:
            if proxy_str in [p["url"] for p in self._proxies]:
                if self._cooldowns.get(proxy_str, 0) <= time.time():
                    self.killed_count += 1
                self._cooldowns[proxy_str] = time.time() + PROXY_COOLDOWN

    def mark_failed(self, proxy_str: str):
        with self._lock:
            if proxy_str not in [p["url"] for p in self._proxies]:
                return
            if self._cooldowns.get(proxy_str, 0) <= time.time():
                self.killed_count += 1
            self._cooldowns[proxy_str] = time.time() + 45

    def get_alive_proxies(self):
        with self._lock:
            now = time.time()
            return [
                p["url"] for p in self._proxies
                if now > self._cooldowns.get(p["url"], 0)
            ]

    def get_all_proxies(self):
        with self._lock:
            return [p["url"] for p in self._proxies]

    def clear(self):
        with self._lock:
            self._proxies = []
            self._cooldowns.clear()
            self.killed_count = 0
            self.initial_total = 0

    @property
    def alive_count(self):
        return len(self.get_alive_proxies())

    def __len__(self):
        return len(self.get_alive_proxies())

    @property
    def has(self):
        return len(self.get_alive_proxies()) > 0
