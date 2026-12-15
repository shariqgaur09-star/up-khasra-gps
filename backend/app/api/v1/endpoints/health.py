from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_health_service
from app.schemas.health import HealthResponse, LivenessResponse
from app.services.health_service import HealthService

router = APIRouter(prefix="/health", tags=["health"])


@router.get(
    "",
    response_model=HealthResponse,
    summary="Readiness: checks database, PostGIS and Redis",
    responses={503: {"model": HealthResponse, "description": "One or more checks failed"}},
)
def readiness(
    response: Response, service: HealthService = Depends(get_health_service)
) -> HealthResponse:
    result = service.check()
    if result.status != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result


@router.get("/live", response_model=LivenessResponse, summary="Liveness: process is up")
def liveness() -> LivenessResponse:
    return LivenessResponse(status="ok")
