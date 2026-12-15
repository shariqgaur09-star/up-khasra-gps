from typing import Literal

from pydantic import BaseModel

CheckStatus = Literal["ok", "error"]


class ComponentHealth(BaseModel):
    status: CheckStatus
    latency_ms: float | None = None
    detail: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app: str
    version: str
    environment: str
    checks: dict[str, ComponentHealth]


class LivenessResponse(BaseModel):
    status: Literal["ok"]
