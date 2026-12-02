"""Party traffic model: one host and nine guest devices per party, as the pages behave.

- Every device polls GET /party/{code}/poll every 1.5 seconds on a timer, without waiting for the
  previous reply (the pages use setInterval), so a slow server is measured, not hidden.
- Guests vote (Poisson, mean `vote_every` seconds each) on a track in the top 10 they last saw, and
  add a track now and then (`add_every`). Each guest votes one request at a time and remembers its
  choices, so it never sends a duplicate vote on purpose.
- The host may press Generate (`generate_every`, local mock runs only) and change track
  (`next_every`: /next, then a /playback report, as the player does when the new track starts).

Every acknowledged vote and add is tallied on the client. `Party.expected_votes` is what the server
must show afterwards; a request with no clear answer (timeout, 5xx) marks that track as uncertain
instead of guessing.
"""
from __future__ import annotations

import asyncio
import contextlib
import math
import random
import string
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import httpx

GENRES = ["pop", "hip hop", "r&b", "rock", "edm", "indie", "latin", "k-pop", "country", "jazz"]
TRACK_GENRES = ["pop", "rock", "edm", "indie", "jazz", "latin"]
GUESTS = 9  # MAX_GUESTS in app/main.py; the host polls too, so 10 devices per party


@dataclass
class Rates:
    poll_interval: float = 1.5  # POLL_INTERVAL_MS in frontend/lib/room.ts
    vote_every: float | None = 60.0  # mean seconds between votes, per guest
    add_every: float | None = 300.0  # mean seconds between added tracks, per guest
    generate_every: float | None = 120.0  # host Generate; None means never
    next_every: float | None = 180.0  # host track change
    max_votes_per_party: int | None = None
    max_adds_per_party: int | None = None
    youtube_ids: bool = True  # added tracks carry a video id, so /next has something to play


@dataclass
class Party:
    label: str
    code: str = ""
    host_key: str = ""
    guests: list[tuple[str, str]] = field(default_factory=list)  # (user_id, user_key)
    queue_ids: list[str] = field(default_factory=list)
    seq: int = 0
    choices: dict[tuple[str, str], int] = field(default_factory=dict)
    expected_votes: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    uncertain_tracks: set[str] = field(default_factory=set)
    votes_acked: int = 0
    votes_sent: int = 0
    adds_acked: list[str] = field(default_factory=list)
    adds_uncertain: set[str] = field(default_factory=set)
    adds_sent: int = 0


class Recorder:
    """Every request: (route, send time on this process's monotonic clock, latency ms, outcome)."""

    def __init__(self):
        self.samples: list[tuple[str, float, float, str]] = []
        self.poll_lag_ms: list[tuple[float, float]] = []  # (scheduled, how late the poll was sent)
        self.statuses: Counter[str] = Counter()

    def add(self, route: str, t_send: float, latency_ms: float, outcome: str, status: str):
        self.samples.append((route, t_send, latency_ms, outcome))
        self.statuses[f"{route} {status}"] += 1


def _kind(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ConnectError):
        return "connect_error"
    if isinstance(exc, httpx.RemoteProtocolError):
        return "protocol_error"
    if isinstance(exc, httpx.ReadError):
        return "read_error"
    return type(exc).__name__


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = max(0, min(len(s) - 1, math.ceil(q / 100 * len(s)) - 1))
    return round(s[k], 1)


class Simulation:
    def __init__(self, base_url: str, parties: list[Party], rates: Rates, *, seed: int = 0,
                 timeout_s: float = 10.0, client_per_device: bool = False, allow_generate: bool = False,
                 theme_prefix: str = "LOAD TEST"):
        if rates.generate_every is not None and not allow_generate:
            raise ValueError("Generate calls the LLM: only allowed against the local mock server")
        self.base_url = base_url.rstrip("/")
        self.parties = parties
        self.rates = rates
        self.rng = random.Random(seed)
        self.timeout = httpx.Timeout(timeout_s, connect=min(timeout_s, 5.0))
        self.client_per_device = client_per_device
        self.allow_generate = allow_generate
        self.theme_prefix = theme_prefix
        self.rec = Recorder()
        self._clients: list[httpx.AsyncClient] = []
        self._shared: httpx.AsyncClient | None = None
        self._tasks: set[asyncio.Task] = set()
        self.stop = asyncio.Event()
        self.t_end = math.inf

    # ── plumbing ──────────────────────────────────────
    def client(self) -> httpx.AsyncClient:
        if self.client_per_device or self._shared is None:
            c = httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout,
                                  limits=httpx.Limits(max_connections=4000, max_keepalive_connections=4000),
                                  headers={"User-Agent": "playlist-mixer-load-test"})
            self._clients.append(c)
            if not self.client_per_device:
                self._shared = c
            return c
        return self._shared

    async def close(self):
        for c in self._clients:
            await c.aclose()

    async def request(self, client: httpx.AsyncClient, route: str, method: str, url: str,
                      **kw) -> tuple[httpx.Response | None, str]:
        t = time.monotonic()
        try:
            r = await client.request(method, url, **kw)
        except Exception as e:  # noqa: BLE001 - every failure is a data point
            kind = _kind(e)
            self.rec.add(route, t, (time.monotonic() - t) * 1000, kind, kind)
            return None, kind
        outcome = "ok" if r.status_code < 400 else f"http_{r.status_code}"
        self.rec.add(route, t, (time.monotonic() - t) * 1000, outcome, str(r.status_code))
        return r, outcome

    def spawn(self, coro):
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _sleep_until(self, t: float) -> bool:
        """Sleep until monotonic time t; False when the run ends first."""
        delay = min(t, self.t_end) - time.monotonic()
        if delay > 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.stop.wait(), timeout=delay)
        return not self.stop.is_set() and time.monotonic() < self.t_end and t <= self.t_end

    # ── setup ─────────────────────────────────────────
    async def setup_party(self, party: Party, index: int) -> bool:
        c = self.client()
        r, outcome = await self.request(c, "create", "POST", "/party/create",
                                        json={"host_id": "load-test-host",
                                              "theme": f"{self.theme_prefix} {party.label}"})
        if outcome != "ok":
            return False
        body = r.json()
        party.code, party.host_key = body["code"], body["host_key"]
        for i in range(GUESTS):
            genre = GENRES[(index + i) % len(GENRES)]
            r, outcome = await self.request(c, "join", "POST", f"/party/{party.code}/join",
                                            json={"display_name": f"Load tester {i + 1}", "genre": genre})
            if outcome != "ok":
                return False
            body = r.json()
            party.guests.append((body["user_id"], body["user_key"]))
        if self.rates.generate_every is not None:
            r, outcome = await self.request(c, "generate-queue", "POST", f"/party/{party.code}/generate-queue",
                                            headers={"X-Host-Key": party.host_key})
            if outcome == "ok":
                party.queue_ids = [q["track_id"] for q in r.json()["queue"]]
        return True

    async def setup(self, concurrency: int = 20) -> int:
        sem = asyncio.Semaphore(concurrency)

        async def one(i, p):
            async with sem:
                return await self.setup_party(p, i)

        results = await asyncio.gather(*(one(i, p) for i, p in enumerate(self.parties)))
        self.parties = [p for p, ok in zip(self.parties, results, strict=True) if ok]
        return len(self.parties)

    # ── traffic ───────────────────────────────────────
    async def _poll_once(self, client, party: Party, scheduled: float):
        self.rec.poll_lag_ms.append((scheduled, (time.monotonic() - scheduled) * 1000))
        r, outcome = await self.request(client, "poll", "GET", f"/party/{party.code}/poll")
        if outcome == "ok":
            body = r.json()
            if body.get("queue"):
                party.queue_ids = [q["track_id"] for q in body["queue"]]
            party.seq = body["now_playing"]["seq"]

    async def device_polls(self, party: Party):
        client = self.client()
        period = self.rates.poll_interval
        t = time.monotonic() + self.rng.uniform(0, period)
        while await self._sleep_until(t):
            self.spawn(self._poll_once(client, party, t))
            t += period

    def _next_gap(self, mean: float) -> float:
        return self.rng.expovariate(1 / mean)

    async def guest_votes(self, party: Party, guest: tuple[str, str]):
        client = self.client()
        uid, key = guest
        t = time.monotonic() + self._next_gap(self.rates.vote_every)
        while await self._sleep_until(t):
            t = time.monotonic() + self._next_gap(self.rates.vote_every)
            cap = self.rates.max_votes_per_party
            if not party.queue_ids or (cap is not None and party.votes_sent >= cap):
                continue
            track = self.rng.choice(party.queue_ids[:10])
            previous = party.choices.get((uid, track), 0)
            value = self.rng.choice([1, -1])
            if value == previous:
                value = -value
            party.votes_sent += 1
            _, outcome = await self.request(client, "vote", "POST", f"/party/{party.code}/vote",
                                            json={"track_id": track, "value": value}, headers={"X-User-Key": key})
            if outcome == "ok":
                party.choices[(uid, track)] = value
                party.expected_votes[track] += value - previous
                party.votes_acked += 1
            elif not outcome.startswith("http_4"):
                party.uncertain_tracks.add(track)  # the server may or may not have counted it

    def _track(self, party: Party) -> dict:
        n = party.adds_sent
        tid = f"load-{party.code}-{n}"
        body = {"id": tid, "name": f"Load test track {n}", "artist": "Load Test",
                "genres": [self.rng.choice(TRACK_GENRES)], "energy": round(self.rng.random(), 2)}
        if self.rates.youtube_ids:
            body["youtube_id"] = "".join(self.rng.choice(string.ascii_letters + string.digits) for _ in range(11))
        return body

    async def add_track(self, client, party: Party, key: str) -> None:
        body = self._track(party)
        party.adds_sent += 1
        r, outcome = await self.request(client, "add-track", "POST", f"/party/{party.code}/add-track",
                                        json=body, headers={"X-User-Key": key})
        if outcome == "ok" and r.json().get("added"):
            party.adds_acked.append(body["id"])
            if body["id"] not in party.queue_ids:
                party.queue_ids.append(body["id"])
        elif not outcome.startswith("http_4"):
            party.adds_uncertain.add(body["id"])

    async def guest_adds(self, party: Party, guest: tuple[str, str]):
        client = self.client()
        t = time.monotonic() + self._next_gap(self.rates.add_every)
        while await self._sleep_until(t):
            t = time.monotonic() + self._next_gap(self.rates.add_every)
            cap = self.rates.max_adds_per_party
            if cap is not None and party.adds_sent >= cap:
                continue
            await self.add_track(client, party, guest[1])

    async def host_generate(self, party: Party):
        client = self.client()
        headers = {"X-Host-Key": party.host_key}
        t = time.monotonic() + self.rng.uniform(0, self.rates.generate_every)
        while await self._sleep_until(t):
            t += self.rates.generate_every
            r, outcome = await self.request(client, "generate-queue", "POST",
                                            f"/party/{party.code}/generate-queue", headers=headers)
            if outcome == "ok":
                party.queue_ids = [q["track_id"] for q in r.json()["queue"]]

    async def host_tracks(self, party: Party):
        client = self.client()
        headers = {"X-Host-Key": party.host_key}
        t = time.monotonic() + self.rng.uniform(0, self.rates.next_every)
        while await self._sleep_until(t):
            t += self.rates.next_every
            r, outcome = await self.request(client, "next", "POST", f"/party/{party.code}/next",
                                            json={"expected_seq": party.seq}, headers=headers)
            if outcome != "ok":
                continue
            np = r.json()["now_playing"]
            party.seq = np["seq"]
            if np.get("track_id"):
                await self.request(client, "playback", "POST", f"/party/{party.code}/playback", headers=headers,
                                   json={"seq": np["seq"], "is_playing": True, "position_ms": 0,
                                         "duration_ms": 200_000})

    async def run(self, duration_s: float, *, guard=None) -> float:
        """Drive traffic for duration_s. Returns the monotonic start time. `guard` may set self.stop."""
        t0 = time.monotonic()
        self.t_end = t0 + duration_s
        loops = []
        for p in self.parties:
            loops += [self.device_polls(p) for _ in range(GUESTS + 1)]
            for g in p.guests:
                if self.rates.vote_every:
                    loops.append(self.guest_votes(p, g))
                if self.rates.add_every:
                    loops.append(self.guest_adds(p, g))
            if self.rates.generate_every is not None:
                loops.append(self.host_generate(p))
            if self.rates.next_every:
                loops.append(self.host_tracks(p))
        if guard is not None:
            loops.append(guard(self, t0))
        await asyncio.gather(*loops)
        # Let requests already sent finish (or time out) so every outcome is recorded.
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
        return t0

    # ── checks ────────────────────────────────────────
    async def verify(self) -> dict:
        """Compare acknowledged votes and adds with what the server now shows."""
        c = self.client()
        lost_votes, lost_adds, mismatched = 0, 0, []
        checked_tracks = 0
        for p in self.parties:
            r, outcome = await self.request(c, "verify", "GET", f"/party/{p.code}/poll")
            if outcome != "ok":
                mismatched.append({"party": p.code, "error": outcome})
                continue
            server = {q["track_id"]: q["votes"] for q in r.json()["queue"]}
            for track, want in p.expected_votes.items():
                if track in p.uncertain_tracks:
                    continue
                checked_tracks += 1
                got = server.get(track)
                if got != want:
                    lost_votes += 1
                    mismatched.append({"party": p.code, "track": track, "expected": want, "server": got})
            for tid in p.adds_acked:
                if tid not in server:
                    lost_adds += 1
                    mismatched.append({"party": p.code, "added": tid, "server": "missing"})
        return {"tracks_checked": checked_tracks, "vote_mismatches": lost_votes, "lost_adds": lost_adds,
                "details": mismatched[:20]}

    def expectations(self) -> list[dict]:
        return [{"code": p.code, "votes": {k: v for k, v in p.expected_votes.items() if k not in p.uncertain_tracks},
                 "adds": p.adds_acked, "votes_acked": p.votes_acked, "votes_sent": p.votes_sent,
                 "adds_sent": p.adds_sent} for p in self.parties]


def summarize(samples: list[tuple[str, float, float, str]], since: float, until: float) -> dict:
    """Per-route count, throughput, latency percentiles and error kinds for requests sent in [since, until)."""
    window = until - since
    by_route: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for route, t, lat, outcome in samples:
        if since <= t < until:
            by_route[route].append((lat, outcome))
    out = {}
    total = errors = 0
    for route, rows in sorted(by_route.items()):
        lats = [lat for lat, _ in rows]
        errs = Counter(o for _, o in rows if o != "ok")
        total += len(rows)
        errors += sum(errs.values())
        out[route] = {"n": len(rows), "rps": round(len(rows) / window, 2), "p50_ms": percentile(lats, 50),
                      "p95_ms": percentile(lats, 95), "p99_ms": percentile(lats, 99),
                      "max_ms": round(max(lats), 1), "errors": dict(errs)}
    return {"window_s": round(window, 1), "requests": total, "rps": round(total / window, 2) if window else 0,
            "errors": errors, "error_rate": round(errors / total, 4) if total else 0.0, "routes": out}
