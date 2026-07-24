from fastapi import APIRouter

from app.api.routes import api_keys, audit, auth, documents, health, jobs

api_router = APIRouter()
api_router.include_router(health.legacy_router)
api_router.include_router(auth.router)
api_router.include_router(documents.router)
api_router.include_router(jobs.router)
api_router.include_router(api_keys.router)
api_router.include_router(audit.router)

