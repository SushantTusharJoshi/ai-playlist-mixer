import re
import time
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator


# Length caps keep guest-supplied text small: it is shown on every device
# every 1.5 seconds and display names reach the LLM prompt.
class Track(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    name: str = Field(max_length=300)
    artist: str = Field(max_length=300)
    genres: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=10)
    energy: float = 0.5
    danceability: float = 0.5
    popularity: float = 0.5
    uri: str | None = Field(default=None, max_length=300)
    album_art: str | None = Field(default=None, max_length=1000)
    # 11-character YouTube video id, for YouTube results and catalog tracks resolved to YouTube.
    youtube_id: str | None = Field(default=None, max_length=32)

class UserProfile(BaseModel):
    id: str
    display_name: str
    source: Literal["custom", "dummy", "spotify"] = "custom"
    genre: str = ""
    top_genres: list[str] = Field(default_factory=list)
    top_artists: list[str] = Field(default_factory=list)
    preferred_energy: float = 0.5
    preferred_danceability: float = 0.5
    candidate_tracks: list[Track] = Field(default_factory=list)

class QueueItem(BaseModel):
    track: Track
    score: float
    reasons: list[str] = Field(default_factory=list)
    votes: int = 0
    matched_users: list[str] = Field(default_factory=list)
    # Who added it by hand: a guest's user id or "host"; "" for generated tracks and older saves.
    added_by: str = ""

class ClusterInfo(BaseModel):
    clusters: dict[str, list[str]] = Field(default_factory=dict)
    n_clusters: int = 0
    cluster_genres: dict[str, list[str]] = Field(default_factory=dict)

class NowPlaying(BaseModel):
    track_id: str = ""
    name: str = ""
    artist: str = ""
    uri: str | None = None
    album_art: str | None = None
    youtube_id: str | None = None
    is_playing: bool = False
    started_at: float = 0
    # Playback sync. seq goes up by one on every track change (play, next, prev,
    # restart, stop), so a client can tell a new track from a repeat poll and an
    # old reply from a new one. position_ms was the position at updated_at.
    seq: int = 0
    source: str = ""  # "spotify", "youtube" or "" when nothing is loaded
    position_ms: int = 0
    duration_ms: int = 0
    updated_at: float = 0
    ended: bool = False  # the queue ran out: nothing left to play

class SkipRecord(BaseModel):
    """One press of Next on a playing track: taste feedback for this party's ranking."""
    track_id: str
    source: str = ""  # "spotify", "youtube" or "" (what the track was playing from)
    genres: list[str] = Field(default_factory=list)  # kept so the genre penalty survives the track leaving the queue
    by: str = ""  # who pressed it: "host" (only the host can press Next)
    at: float = 0

class AuditEntry(BaseModel):
    """One action kept in the party's history: a host veto (in `audit_log`), or a guest leaving (in
    `left_log`: action "leave", the guest's name in `name`, their user id in `by`, and no track)."""
    action: str
    track_id: str
    name: str = ""
    replacement_id: str = ""  # the track the ranking agent put in its place, "" if none was eligible
    by: str = "host"
    at: float = 0

class PartySession(BaseModel):
    code: str
    host_id: str
    theme: str = "balanced party"
    members: list[UserProfile] = Field(default_factory=list)
    queue: list[QueueItem] = Field(default_factory=list)
    cluster_info: ClusterInfo | None = None
    ai_summary: str = ""
    last_summary_at: float = 0
    summary_key: str = ""  # hash of the prompt behind ai_summary
    now_playing: NowPlaying = Field(default_factory=NowPlaying)
    spotify_token: str = ""
    spotify_refresh: str = ""
    spotify_expires_at: float = 0
    # Track ids played before the current one, oldest first. Previous pops from it,
    # and Next skips anything in it.
    history: list[str] = Field(default_factory=list)
    # Skips in this party, oldest first; ranking turns them into a small penalty.
    skips: list[SkipRecord] = Field(default_factory=list)
    # Track ids the host vetoed: never queued again in this party (Generate, replacements, adds).
    # A set for the membership checks; at most VETO_MAX (main.py) per party.
    vetoed: set[str] = Field(default_factory=set)
    # Host actions, oldest first (vetoes with their replacement).
    audit_log: list[AuditEntry] = Field(default_factory=list)
    # Guests who left, oldest first. Kept apart from audit_log, so leaves can never push veto records out.
    left_log: list[AuditEntry] = Field(default_factory=list)
    # Joins this party has accepted over its life (at most settings.max_joins_per_party).
    joins: int = 0
    # Secret returned only to the device that created the party. Host-only
    # endpoints (playback, queue generation, Spotify token) require it.
    host_key: str = ""
    # Per-guest secrets handed out on join: user_key -> user_id.
    member_keys: dict[str, str] = Field(default_factory=dict)
    # Net votes per track, and each voter's current choice ("voter|track" -> -1 or 1).
    votes: dict[str, int] = Field(default_factory=dict)
    vote_choices: dict[str, int] = Field(default_factory=dict)
    # Joins that arrived with UTM tags, counted per "source|medium|campaign" ("" for a missing tag).
    # Counts only: nothing links a tag to a guest. Host-only (GET /party/{code}/utm).
    utm_counts: dict[str, int] = Field(default_factory=dict)
    # End-of-night rating per guest (user id -> 1 to 5), at most one each, changeable. Host sees counts only
    # (GET /party/{code}/ratings); a guest sees only their own. rating_changes counts each guest's changes.
    ratings: dict[str, int] = Field(default_factory=dict)
    rating_changes: dict[str, int] = Field(default_factory=dict)
    # Last time anyone polled or changed this party; drives idle expiry.
    last_active_at: float = Field(default_factory=time.time)

class CreatePartyRequest(BaseModel):
    host_id: str = "host-dev"
    theme: str = "balanced party"

UTM_MAX_LEN = 64
_UTM_SAFE = re.compile(r"^[a-z0-9._-]+$")


class UtmTags(BaseModel):
    """Campaign tags from the link a guest opened. A value that is not a short, safe token
    (letters, digits, dot, underscore, hyphen; at most 64) is dropped, never an error: a guest
    cannot fix the link they were sent, so a bad tag must not block the join."""
    source: str | None = None
    medium: str | None = None
    campaign: str | None = None

    @field_validator("source", "medium", "campaign", mode="before")
    @classmethod
    def _safe(cls, v):
        if not isinstance(v, str):
            return None
        v = v.strip().lower()
        return v if len(v) <= UTM_MAX_LEN and _UTM_SAFE.match(v) else None

    def key(self) -> str | None:
        """'source|medium|campaign' for counting, or None when no tag survived."""
        tags = (self.source or "", self.medium or "", self.campaign or "")
        return "|".join(tags) if any(tags) else None


class JoinRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=40)
    genre: str | None = Field(default="", max_length=40)  # optional: empty, null or missing joins with no genre
    utm: UtmTags | None = None

    @field_validator("utm", mode="before")
    @classmethod
    def _utm_object_or_absent(cls, v):
        return v if isinstance(v, dict) else None  # "utm": "x" and the like count as no tags

class JoinDummyRequest(BaseModel):
    dummy_user_id: str

class VoteRequest(BaseModel):
    track_id: str
    value: Literal[-1, 1]
    voted_by: str = ""

class RateRequest(BaseModel):
    value: int = Field(strict=True, ge=1, le=5)  # strict: true, 4.5, 5.0 and "5" are refused

class SearchRequest(BaseModel):
    query: str = Field(max_length=100)
    limit: int = Field(default=20, ge=1, le=20)

class NowPlayingRequest(BaseModel):
    track_id: str = Field(max_length=120)
    name: str = Field(max_length=300)
    artist: str = Field(max_length=300)
    uri: str | None = Field(default=None, max_length=300)
    album_art: str | None = Field(default=None, max_length=1000)
    youtube_id: str | None = Field(default=None, max_length=32)
    is_playing: bool = True
    started_at: float = 0


class VetoRequest(BaseModel):
    track_id: str = Field(min_length=1, max_length=120)

class PlayRequest(BaseModel):
    track_id: str = Field(min_length=1, max_length=120)

class SkipRequest(BaseModel):
    # The seq the client was showing. If the room already moved on (a second tab,
    # or a track-end event racing a button press), the skip is not applied twice.
    expected_seq: int | None = None
    repeat: bool = False
    shuffle: bool = False
    # True when the host pressed Next on a playing track (a skip, recorded as feedback). False for a
    # track that ended or could not load, which says nothing about taste.
    skipped: bool = False

class PlaybackRequest(BaseModel):
    seq: int
    is_playing: bool
    position_ms: int = Field(default=0, ge=0, le=24 * 3600 * 1000)
    duration_ms: int = Field(default=0, ge=0, le=24 * 3600 * 1000)
