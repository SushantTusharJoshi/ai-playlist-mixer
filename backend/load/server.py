"""The real app, instrumented for local load runs. Never deploy this module.

Start it the way the Procfile starts production (one gunicorn worker, uvicorn class):

    cd backend
    ROOM_STATE_PATH=/tmp/x/rooms.json gunicorn load.server:app -w 1 -k uvicorn.workers.UvicornWorker \
        --bind 127.0.0.1:8765

What it changes, and nothing else:
- The LLM agent gets one provider: a counting mock. No key is read and no network call is made, so a
  load run can press Generate as often as it likes. Provider keys, Spotify and YouTube settings are
  blanked as a second guard (no upstream search either).
- room_store is a RoomStore subclass that times every save: waiting for the party's write lock, the
  snapshot (taken under STATE_LOCK, so polls wait for it), and the whole call.
- _refresh_summary is wrapped to log each decision (called, cached, cooldown, in_flight) per party,
  with the prompt key, so a call for an unchanged room (a cache bypass) shows up.
- A sampler task records event loop lag and busy threadpool threads every 100 ms.
- MAX_PARTIES is lifted, so a ramp can find the breaking point above the production cap.
- GET /__load/stats returns all of it. ?drain=1 clears the timing samples (the counters stay).
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import threading
import time
from collections import Counter, defaultdict

import anyio.to_thread

from app import main
from app.agents.llm_agent import LLMAgent, build_summary_prompt, summary_key
from app.llm.providers import Completion
from app.persistence import STATE_LOCK, RoomStore

for _name in ("groq_api_key", "openai_api_key", "bedrock_model_id", "youtube_api_key",
              "spotify_client_id", "spotify_client_secret"):
    setattr(main.settings, _name, "")
# A ramp measures past the production cap, so the cap must not refuse its parties.
main.settings.max_parties = 1_000_000

MOCK_LATENCY_S = float(os.environ.get("LOAD_MOCK_LLM_LATENCY_S", "0.4"))


class CountingMockProvider:
    """Stands in for Groq. Sleeps like a real call (in a worker thread, as the real SDK does) and counts."""

    name = "load-mock"
    model = "load-mock"

    def __init__(self, latency_s: float):
        self.latency_s = latency_s
        self.calls = 0
        self._lock = threading.Lock()

    def complete(self, prompt, *, system=None, max_tokens=512, temperature=0.0):
        with self._lock:
            self.calls += 1
        time.sleep(self.latency_s)
        text = "Two crews tonight: pop fans and rockers, and the queue takes turns between them."
        return Completion(text=text, model=self.model, provider=self.name, latency_ms=self.latency_s * 1000)


class TimedRoomStore(RoomStore):
    def __init__(self, path, idle_ttl_seconds):
        super().__init__(path, idle_ttl_seconds)
        self._local = threading.local()
        self.samples: list[tuple[float, float, float, float, int]] = []  # (at, total, wait, snapshot, bytes)
        self.max_bytes = 0
        self.failures = 0

    @contextlib.contextmanager
    def _party_lock(self, code):
        t = time.perf_counter()
        with super()._party_lock(code):
            if self._local.wait_ms is None:  # the save's own lock, not a later expiry delete
                self._local.wait_ms = (time.perf_counter() - t) * 1000
            yield

    def snapshot(self, parties, code):
        t = time.perf_counter()
        text = super().snapshot(parties, code)
        self._local.snapshot_ms = (time.perf_counter() - t) * 1000
        self._local.bytes = len(text or "")
        return text

    def state_bytes(self) -> int:
        return sum(f.stat().st_size for f in self.dir.glob("*.json")) if self.dir and self.dir.is_dir() else 0

    def save(self, parties, code):
        t = time.perf_counter()
        self._local.wait_ms = None
        self._local.snapshot_ms = 0.0
        self._local.bytes = 0
        ok = super().save(parties, code)
        total = (time.perf_counter() - t) * 1000
        if not ok:
            self.failures += 1
        self.max_bytes = max(self.max_bytes, self._local.bytes)
        self.samples.append((time.time(), total, self._local.wait_ms or 0.0, self._local.snapshot_ms, self._local.bytes))
        return ok


mock = CountingMockProvider(MOCK_LATENCY_S)
main.llm_agent = LLMAgent([mock])
main.room_store = TimedRoomStore(main.settings.room_state_path or None, main.settings.room_idle_ttl_seconds)

summary_outcomes: Counter[str] = Counter()
summary_calls: dict[str, list[float]] = defaultdict(list)  # party code -> start time of each model call
summary_bypasses: list[dict] = []
_original_refresh = main._refresh_summary


async def _logged_refresh(p, members, queue, now_playing):
    key = summary_key(build_summary_prompt(members, queue, now_playing))
    with STATE_LOCK:
        prior_text, prior_key = p.ai_summary, p.summary_key
    started = time.time()
    outcome = await _original_refresh(p, members, queue, now_playing)
    summary_outcomes[outcome] += 1
    if outcome == "called":
        summary_calls[p.code].append(started)
        if prior_text and key == prior_key:
            summary_bypasses.append({"party": p.code, "at": started})
    return outcome


main._refresh_summary = _logged_refresh

_lag: list[tuple[float, float, int]] = []  # (at, loop lag ms, busy threadpool threads)
_sampler: asyncio.Task | None = None


async def _sample_forever():
    limiter = anyio.to_thread.current_default_thread_limiter()
    while True:
        t = time.perf_counter()
        await asyncio.sleep(0.1)
        lag = (time.perf_counter() - t - 0.1) * 1000
        _lag.append((time.time(), max(lag, 0.0), int(limiter.borrowed_tokens)))
        if len(_lag) > 20000:
            del _lag[:10000]


app = main.app


@app.get("/__load/stats", include_in_schema=False)
async def load_stats(drain: int = 0):
    global _sampler
    if _sampler is None:
        _sampler = asyncio.get_running_loop().create_task(_sample_forever())
    store = main.room_store
    limiter = anyio.to_thread.current_default_thread_limiter()
    body = {
        "pid": os.getpid(),
        "parties": len(main.PARTIES),
        "saves": store.saves,
        "save_failures": store.failures,
        "save_samples": list(store.samples),
        "max_state_bytes": store.max_bytes,
        "state_file_bytes": store.state_bytes(),  # all party files together
        "loop_samples": list(_lag),
        "threadpool_limit": int(limiter.total_tokens),
        "llm_mock_calls": mock.calls,
        "llm_agent_calls": main.llm_agent.calls,
        "summary_outcomes": dict(summary_outcomes),
        "summary_calls": {k: list(v) for k, v in summary_calls.items()},
        "summary_bypasses": list(summary_bypasses),
        "mock_latency_s": MOCK_LATENCY_S,
    }
    if drain:
        store.samples.clear()
        _lag.clear()
    return body
