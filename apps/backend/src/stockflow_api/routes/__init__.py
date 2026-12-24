"""All routes. Their contract is ``apps/backend/docs/api.md``."""

from fastapi import APIRouter

from . import models, results, runs, service, stories

router = APIRouter(prefix="/api/v1")
for part in (service, models, stories, runs, results):
    router.include_router(part.router)
