from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin,
    admin_plots,
    admin_system,
    auth,
    health,
    khasra,
    sync,
    villages,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(villages.router)
api_router.include_router(khasra.router)
api_router.include_router(admin.router)
api_router.include_router(admin_plots.router)
api_router.include_router(admin_system.router)
api_router.include_router(sync.router)
