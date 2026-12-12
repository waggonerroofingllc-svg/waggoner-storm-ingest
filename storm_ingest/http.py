"""Polite HTTP: per-host rate limiting (thread-safe), Retry-After aware backoff on 429/5xx, bounded retries."""
import logging, threading, time
from urllib.parse import urlparse
import requests
from . import config

log = logging.getLogger("storm.http")
_session = requests.Session()
_session.headers["User-Agent"] = config.USER_AGENT
_lock = threading.Lock()
_next_slot = {}          # host -> earliest monotonic time the next request may start

class HttpError(RuntimeError):
    pass

def _reserve(host, gap):
    with _lock:
        now = time.monotonic()
        t = max(now, _next_slot.get(host, 0.0))
        _next_slot[host] = t + gap
    if t > now: time.sleep(t - now)

def _pause_host(host, seconds):
    """After a 429/5xx every thread talking to that host waits."""
    with _lock:
        _next_slot[host] = max(_next_slot.get(host, 0.0), time.monotonic() + seconds)

def get(url, *, tries=6, timeout=(10, 120), allow_404=False, **kw):
    host = urlparse(url).netloc
    gap = config.HOST_MIN_INTERVAL.get(host, config.DEFAULT_MIN_INTERVAL)
    delay = 15.0
    last_err = None
    for attempt in range(1, tries + 1):
        _reserve(host, gap)
        try:
            r = _session.get(url, timeout=timeout, **kw)
        except requests.RequestException as e:
            last_err = e
            log.warning("GET %s failed (%s), attempt %d/%d", url, e.__class__.__name__, attempt, tries)
            _pause_host(host, min(delay, 60)); time.sleep(min(delay, 60)); delay *= 2; continue
        if r.status_code == 404 and allow_404: return r
        if r.status_code in (429, 500, 502, 503, 504):
            ra = r.headers.get("Retry-After")
            sleep = min(float(ra) if ra and ra.replace(".", "", 1).isdigit() else delay, 300)
            log.warning("GET %s -> %s, backing off %.0fs (attempt %d/%d)", url, r.status_code, sleep, attempt, tries)
            last_err = HttpError(f"{r.status_code} {url}")
            _pause_host(host, sleep); time.sleep(sleep); delay *= 2; continue
        if r.status_code >= 400:
            raise HttpError(f"{r.status_code} {url}")
        return r
    raise HttpError(f"giving up on {url}: {last_err}")
