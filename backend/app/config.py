from pydantic import ConfigDict
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = ConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    frontend_url: str = "http://localhost:3000"
    backend_url: str = "http://localhost:8000"
    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_redirect_uri: str = "http://localhost:8000/auth/spotify/callback"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    # Optional third provider. Off unless BEDROCK_MODEL_ID is set and AWS credentials are found.
    bedrock_model_id: str = ""
    aws_region: str = ""
    # Empty: try groq, then openai, then bedrock. Or name exactly one of them.
    llm_provider: str = ""
    youtube_api_key: str = ""
    # 80% of 175, the lowest load that collapsed in the 2026-12-02 runs at 10 devices per party polling every
    # 1.5 s (Apple M4 Pro laptop). Deliberately conservative: that 175 collapse looks like the load client
    # running out of CPU, the same run was healthy at 200 and 225, and the knee is between 225 and 250.
    # Party 141 gets a 503 instead of slowing every party. The owner can raise it after a quiet re-run. See
    # docs/load/load-10-people-1.5s-polls-2026-12-02.md. Set MAX_PARTIES lower if the host CPU is slower.
    max_parties: int = 140
    max_queue: int = 200
    youtube_calls_per_minute: int = 30
    # Tracks Generate Queue aims for. Kept between 20 and 30 (the proposal's MVP scope): a value
    # outside that range is clamped. Hand-added tracks count toward it and are never dropped.
    playlist_size: int = 25
    # Room state file. Production mounts a Railway volume and points this at it.
    # Set to an empty string to turn persistence off.
    room_state_path: str = "data/rooms.json"
    room_idle_ttl_seconds: int = 6 * 3600
    # Joins a party accepts over its whole life (3 x MAX_GUESTS in main.py). Leaving frees a seat, so without
    # a lifetime cap one device could join and leave without limit and grow the party file and its votes.
    max_joins_per_party: int = 27
    # Energy arc over the night (FairnessAgent.rerank, arc=True): Generate Queue and votes order the queue to
    # rise gently to a peak and wind down at the end, and when the genre rule leaves only big energy steps they
    # take the gentlest. Off by default because it changes today's order; see README, "Energy arc".
    energy_arc: bool = False
    # Gentler forced step without the arc (FairnessAgent.rerank, gentle_forced=True): when every track that fits
    # the genre rule is a big energy step, the gentlest of them goes first. The arc has its own version. Off by
    # default because it changes today's order; see README, "Energy arc".
    gentle_forced_step: bool = False

settings = Settings()
