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
    # About 80% of where one instance broke in the 2026-11-29 load run (healthy at 400, collapsed at 500 on
    # an Apple M4 Pro laptop): party 401 gets a 503 instead of slowing every party. See
    # docs/load/load-poll-encoding-2026-11-29.md. Set MAX_PARTIES lower if the host CPU is slower.
    max_parties: int = 400
    max_queue: int = 200
    youtube_calls_per_minute: int = 30
    # Tracks Generate Queue aims for. Kept between 20 and 30 (the proposal's MVP scope): a value
    # outside that range is clamped. Hand-added tracks count toward it and are never dropped.
    playlist_size: int = 25
    # Room state file. Production mounts a Railway volume and points this at it.
    # Set to an empty string to turn persistence off.
    room_state_path: str = "data/rooms.json"
    room_idle_ttl_seconds: int = 6 * 3600

settings = Settings()
