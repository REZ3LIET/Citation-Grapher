from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # No env_file: the tool runs inside other people's projects and must not read their .env.
    model_config = SettingsConfigDict(env_prefix="CITATION_GRAPHER_", extra="ignore")

    runs_dir: Path = Path("citation-grapher-out")
    openalex_base_url: str = "https://api.openalex.org"
    openalex_api_key: SecretStr | None = None  # optional; see core/key.py
    max_pages_per_query: int = 3
    max_candidates_per_parent_direction: int = 600
    # If a paper has more citing papers than that: pages of 100 that also match the keywords. Each costs
    # ten times as much as an ordinary page.
    matching_pages_per_seed: int = 10
    matching_pages_per_paper: int = 3
    max_pending_candidates_per_depth: int = 10_000
    max_provider_requests_per_run: int = 1_500
    # Defaults for new runs; each run saves its own values. Both count the papers in the graph.
    default_pause_at: int = 500
    default_max_papers: int = 1_000
    # Abstracts shorter than this cannot be checked against the keyword filter. Such papers are
    # looked up elsewhere, and are "unchecked" if that gives nothing.
    keyword_min_abstract_words: int = 20
    # Answers of OpenAlex and arXiv are reused for this long; 0 turns that off. See providers/cache.py.
    cache_hours: float = 24.0
    cache_max_mb: float = 500.0
    request_timeout_seconds: float = 20.0
    provider_max_retries: int = 3
    provider_retry_base_seconds: float = 0.5
    provider_retry_max_seconds: float = 8.0
