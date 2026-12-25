"""Explicit inventory, including routes excluded from OpenAPI."""

from fastapi import APIRouter
from fastapi.routing import APIRoute, iter_route_contexts

PUBLIC = {"health_live", "health_ready", "create_login_captcha", "create_session"}
PERSONAL = {
    "get_current_session",
    "delete_current_session",
    "change_own_password",
    "get_my_admin_profile",
    "get_my_permissions",
}
INSTITUTION_READ = {
    "list_medical_institutions",
    "get_medical_institution_summary",
    "get_medical_institution",
}
ADMIN = {
    "get_permission_tree",
    "set_role_permissions",
    "list_departments",
    "get_department",
    "create_department",
    "update_department",
    "delete_department",
    "list_roles",
    "get_role",
    "create_role",
    "update_role",
    "delete_role",
    "create_registration_captcha",
    "create_admin_user",
    "update_admin_user",
    "set_admin_user_status",
    "list_admin_users",
    "list_admin_user_options",
    "get_admin_user",
    "list_operation_logs",
    "list_operation_log_definitions",
    "get_operation_log_summary",
    "get_operation_log",
}
BUSINESS = {
    "list_literature_sources",
    "get_literature_options",
    "count_literature",
    "list_literature_results",
    "update_literature_source",
    "test_literature_source",
    "set_literature_source_status",
    "list_literature_diseases",
    "create_literature_disease",
    "update_literature_disease",
    "list_ods_institution_options",
    "preview_medical_institution_code",
    "create_medical_institution",
    "update_medical_institution",
    "set_medical_institution_status",
    "get_ods_summary",
    "list_ods_import_batches",
    "get_ods_import_batch",
    "list_ods_batch_files",
    "get_ods_file",
    "list_ods_file_sheets",
    "get_ods_field_dictionary",
    "list_ods_import_tasks",
    "get_ods_sheet",
    "list_ods_raw_records",
    "get_ods_import_task",
    "list_ods_import_errors",
    "get_ods_import_error",
    "create_ods_import_batch",
    "void_ods_import_batch",
    "retry_ods_failed_rows",
    "rescan_ods_file",
    "void_ods_file",
}


def validate_routes(router: APIRouter) -> None:
    remaining = PUBLIC | PERSONAL | INSTITUTION_READ | ADMIN | BUSINESS
    for context in iter_route_contexts(router.routes):
        route = context.original_route
        if (
            not isinstance(route, APIRoute)
            or route.operation_id not in remaining
            or len(context.methods or ()) != 1
        ):
            raise ValueError(f"unclassified or duplicate API route: {context.path}")
        remaining.remove(route.operation_id)
