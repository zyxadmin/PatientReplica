from fastapi import APIRouter

from app.modules.admin_users.router import query_router
from app.modules.admin_users.router import router as admin_users_router
from app.modules.auth.router import router as auth_router
from app.modules.health.router import router as health_router
from app.modules.literature.router import router as literature_router
from app.modules.literature.search_router import router as search_router
from app.modules.literature.source_router import router as sources_router
from app.modules.medical_institutions.router import router as institutions_router
from app.modules.ods.router import router as ods_router
from app.modules.operation_logs.router import router as logs_router
from app.modules.rbac.router import router as rbac_router

router = APIRouter(prefix="/api/v1")
router.include_router(health_router)
router.include_router(auth_router)
router.include_router(admin_users_router)
router.include_router(query_router)
router.include_router(logs_router)
router.include_router(rbac_router)
router.include_router(institutions_router)
router.include_router(ods_router)
router.include_router(literature_router)
router.include_router(sources_router)
router.include_router(search_router)
