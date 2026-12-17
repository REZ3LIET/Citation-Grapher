from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .topics.keywords import KeywordExpressionError, parse_expression


Direction = Literal["backward", "forward", "both"]


class RunCreate(BaseModel):
    seeds: list[str] = Field(min_length=1)
    # Boolean keyword filter on title + abstract (see topics/keywords.py). Only matching
    # papers and the seeds are retained.
    keyword_expression: str = Field(min_length=1, max_length=2000)
    min_year: int = Field(ge=1000, le=3000)
    max_year: int = Field(ge=1000, le=3000)
    direction: Direction = "both"
    depth: int = Field(default=1, ge=1, le=3)
    # Papers without a usable abstract go to a separate list, unless the user wants them in the graph.
    include_unchecked: bool = False
    # Both limits count the papers in the graph.
    pause_at: int = Field(default=500, ge=0)  # 0 = never pause
    max_papers: int = Field(default=1_000, ge=1, le=10_000)

    @model_validator(mode="after")
    def validate_configuration(self):
        self.seeds = list(dict.fromkeys(seed.strip() for seed in self.seeds if seed.strip()))
        if not self.seeds:
            raise ValueError("At least one seed paper is required")
        try:
            self.keyword_expression = parse_expression(self.keyword_expression).source
        except KeywordExpressionError as exc:
            raise ValueError(f"Keyword filter: {exc}") from exc
        if self.min_year > self.max_year:
            raise ValueError("Minimum year must not exceed maximum year")
        return self


class RunSummary(BaseModel):
    id: str
    phase: str
    outcome: str | None
    config: dict
    counters: dict
    warnings: list
    exclusions: list
    coverage: dict
    error_code: str | None
    error: str | None
    created_at: datetime
    updated_at: datetime
