"""Pydantic request / response models for the FastAPI layer.

Keeping these in one file so the frontend TypeScript types stay easy to
generate (openapi.json -> openapi-typescript -> api.ts).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr


# ------------------------------------------------------------------ core
class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    tickers: int | None = None
    tickers_with_prices: int | None = None
    price_rows: int | None = None
    error: str | None = None
    checks: dict[str, Literal["ok", "unavailable", "unconfigured"]] | None = None


# -------------------------------------------------------------- universe
class UniverseRow(BaseModel):
    official_close: float | None = None
    live_price: float | None = None
    live_time: str | None = None
    series: str | None = None
    last_trade: str | None = None
    technical_only: bool = False
    company_name: str | None = None
    ticker: str
    symbol: str | None = None
    sector: str | None = None
    industry: str | None = None


# ----------------------------------------------------------------- prices
class PriceBar(BaseModel):
    source: str | None = None
    date: date
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    adj_close: float | None = None
    volume: int | None = None


# ------------------------------------------------------------------- news
class NewsItem(BaseModel):
    published_at: datetime
    headline: str | None = None
    source: str | None = None
    url: str | None = None
    polarity: float | None = None
    pos: float | None = None
    neg: float | None = None
    neu: float | None = None


class SentimentDay(BaseModel):
    date: date
    polarity: float | None = None
    n_headlines: int | None = None


# ----------------------------------------------------------------- agents
AgentName = Literal["technical", "sentiment", "momentum", "fundamental"]


class AgentScoreRow(BaseModel):
    ticker: str
    score: float | None
    imputed: bool = False
    sector: str | None = None
    industry: str | None = None


class AgentHistoryPoint(BaseModel):
    date: date
    agent: str
    score: float | None
    imputed: bool = False


# ---------------------------------------------------------------- combine
class CombineRequest(BaseModel):
    asof: date | None = None
    n: int = Field(10, ge=1, le=50, description="Names per side")
    mode: Literal["weighted", "consensus", "hybrid"] = "weighted"
    weights: dict[str, float] | None = None
    max_names_per_sector: int = 3
    consensus_k: int = 3


class CombineRow(BaseModel):
    ticker: str
    sector: str | None = None
    composite: float
    technical: float = 50.0
    sentiment: float = 50.0
    momentum: float = 50.0
    fundamental: float = 50.0


class CombineOut(BaseModel):
    asof: date
    mode: str | None = None
    weights: dict[str, float] | None = None
    longs: list[CombineRow]
    shorts: list[CombineRow]
    note: str | None = None


class CombineQuery(BaseModel):
    asof: date | None = None
    n: int = Field(10, ge=1, le=50)
    mode: Literal["weighted", "consensus", "hybrid"] = "weighted"
    technical: float | None = Field(None, ge=0, le=100)
    sentiment: float | None = Field(None, ge=0, le=100)
    momentum: float | None = Field(None, ge=0, le=100)
    fundamental: float | None = Field(None, ge=0, le=100)


# ---------------------------------------------------------------- backtest
class BacktestRequest(BaseModel):
    start: date
    end: date
    n: int = Field(10, ge=3, le=30)


class EquityPoint(BaseModel):
    date: date
    equity: float


class BacktestSummary(BaseModel):
    start: date
    end: date
    n_per_side: int
    rebalance: str = "monthly"
    total_return: float
    annual_return: float
    annual_vol: float
    sharpe: float
    max_drawdown: float
    n_days: int
    longs_last: list[str] = []
    shorts_last: list[str] = []
    equity_curve: list[EquityPoint] = []


class BacktestJobRef(BaseModel):
    job_id: str
    status: Literal["queued", "started", "finished", "failed"]
    result_key: str | None = None


class BacktestNotice(BaseModel):
    note: str


class JobStatusOut(BaseModel):
    job_id: str
    status: str
    result: dict[str, Any] | None
    error: str | None
    result_key: str | None
    result_url: str | None


# -------------------------------------------------------------------- auth
Username = Annotated[str, Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")]


class UsernameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Username


class LoginRequest(BaseModel):
    email: EmailStr | Username
    password: SecretStr


class SignupRequest(BaseModel):
    email: EmailStr
    username: Username | None = None
    password: SecretStr | None = None
    clerk_subject: str | None = Field(None, min_length=1, max_length=255)
    is_admin: bool = False


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = 3600


class UserOut(BaseModel):
    username: str | None = None
    id: str
    email: str
    is_admin: bool = False
    email_verified: bool = True


class EmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr


class RegisterRequest(EmailRequest):
    username: Username | None = None
    password: SecretStr = Field(min_length=12, max_length=256)


class EmailTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr = Field(min_length=32, max_length=256)


class ResetPasswordRequest(EmailTokenRequest):
    password: SecretStr = Field(min_length=12, max_length=256)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr = Field(min_length=1, max_length=256)
    password: SecretStr = Field(min_length=12, max_length=256)


class AuthMessage(BaseModel):
    message: str
