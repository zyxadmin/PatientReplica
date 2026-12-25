"""Failure handling for registered writes after origin and CSRF verification."""

from fastapi import Request
from fastapi.exceptions import RequestValidationError

from app.core.exceptions import ApplicationError
from app.core.logging import logger
from app.modules.auth.service import Authentication
from app.modules.auth.tokens import Principal
from app.modules.operation_logs import events
from app.modules.operation_logs.recorder import Recorder

_FIXED = {
    "update_literature_source": events.SOURCE_UPDATE,
    "test_literature_source": events.SOURCE_TEST,
    "create_literature_disease": events.DISEASE_CREATE,
    "change_own_password": events.CHANGE_PASSWORD,
    "create_department": "departments.create",
    "delete_department": "departments.delete",
    "create_role": "roles.create",
    "delete_role": "roles.delete",
    "set_role_permissions": "roles.update_permissions",
    "create_medical_institution": events.INSTITUTION_CREATE,
    "update_medical_institution": events.INSTITUTION_UPDATE,
    "create_ods_import_batch": events.ODS_CREATE_BATCH,
    "rescan_ods_file": events.ODS_RESCAN_FILE,
    "retry_ods_failed_rows": events.ODS_RETRY_FAILED_ROWS,
    "void_ods_file": events.ODS_VOID_FILE,
    "void_ods_import_batch": events.ODS_VOID_BATCH,
}
_STATUS = {
    "set_literature_source_status": "literature_sources",
    "update_literature_disease": "literature_diseases",
    "set_admin_user_status": "admin_users",
    "set_medical_institution_status": "medical_institutions",
    "update_department": "departments",
    "update_role": "roles",
}
AUDITED_WRITES = _FIXED.keys() | _STATUS.keys() | {"create_admin_user", "update_admin_user"}
BODY_INDEPENDENT = {**_FIXED, "create_admin_user": events.CREATE}


async def early_actions(request: Request, operation: str) -> tuple[str, ...]:
    """Only needed when a denial or validation error preceded service execution."""
    if operation in _FIXED:
        return (_FIXED[operation],)
    # FastAPI has already read these JSON routes. Never inspect an upload or retain a body.
    data = {}
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    is_json = media_type == "application/json" or (
        media_type.startswith("application/") and media_type.endswith("+json")
    )
    if is_json and await request.body():
        parsed = await request.json()
        if isinstance(parsed, dict):
            data = parsed
    actions = []
    if operation == "create_admin_user":
        actions.append(events.CREATE)
        if data.get("is_admin") is True:
            actions.append(events.GRANT)
        if isinstance(data.get("memberships"), list) and data["memberships"]:
            actions.append(events.MEMBER)
    elif operation == "update_admin_user":
        if {"phone", "real_name", "email"}.intersection(data):
            actions.append(events.UPDATE)
        if isinstance(data.get("is_admin"), bool):
            actions.append(events.GRANT if data["is_admin"] else events.REVOKE)
        if "memberships" in data:
            actions.append(events.MEMBER)
    elif operation == "set_literature_source_status":
        if isinstance(data.get("enabled"), bool):
            actions.append(events.SOURCE_ENABLE if data["enabled"] else events.SOURCE_DISABLE)
    elif operation == "update_literature_disease":
        if set(data) == {"version", "enabled"} and isinstance(data["enabled"], bool):
            actions.append(events.DISEASE_ENABLE if data["enabled"] else events.DISEASE_DISABLE)
        else:
            actions.append(events.DISEASE_UPDATE)
    elif operation in _STATUS:
        module = _STATUS[operation]
        if module in ("departments", "roles") and {"name", "description"}.intersection(data):
            actions.append(module + ".update")
        status = data.get("status")
        if type(status) is int and status in (0, 1):
            actions.append(module + (".enable" if status else ".disable"))
    return tuple(actions)


async def record_failure(
    request: Request,
    operation: str,
    auth: Authentication,
    user: Principal,
    log: Recorder,
    exc: Exception,
) -> None:
    try:
        if isinstance(exc, ApplicationError):
            if exc.status == 401:
                return
            code = exc.code
        elif isinstance(exc, RequestValidationError):
            code = "COMMON_VALIDATION_ERROR"
        else:
            code = "COMMON_INTERNAL_ERROR"
        if log.actor is None:
            # Body validation may run before the service checks a signed session.
            if code != "COMMON_VALIDATION_ERROR":
                return
            account = await auth.require_account(user)
            log.actor = (account.id, account.real_name)
        if not log.attempts:
            log.attempts = await early_actions(request, operation)
        log.failure(code)
    except Exception:
        logger.warning(
            "operation_log_unavailable", extra={"fields": {"request_id": log.request_id}}
        )
