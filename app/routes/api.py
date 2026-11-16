"""Assemble resident APIs while keeping each responsibility in its own module."""

from fastapi import APIRouter

from app.routes.knowledge_api import router as knowledge_router
from app.routes.material_api import router as material_router
from app.routes.practice_api import router as practice_router
from app.routes.task_api import router as task_router
from app.routes.theory_design_api import router as theory_design_router

router = APIRouter()
router.include_router(practice_router)
router.include_router(task_router)
router.include_router(knowledge_router)
router.include_router(material_router)
router.include_router(theory_design_router)
