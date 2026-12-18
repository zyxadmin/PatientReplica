"""Fictional wire examples for the ambiguous upload and column selection cases."""

from copy import deepcopy
from typing import Any

from app.common.responses import Success
from app.modules.ods.schema import (
    DuplicateFile,
    RecordPage,
    RejectedFile,
    UploadConflict,
    UploadInvalid,
    UploadReceipt,
)

_DUPLICATE = DuplicateFile(
    index=0, result="DUPLICATE", existing_batch_id="12", existing_file_id="13"
)
_REJECTED = RejectedFile(index=1, result="REJECTED", reason_code="EMPTY_FILE")


def add_response_examples(document: dict[str, Any]) -> None:
    """Attach validated examples after FastAPI drops explicit nulls from example objects."""
    examples: dict[str, dict[str, object]] = {
        "create_ods_import_batch": {
            "202": UPLOAD_ACCEPTED,
            "409": UPLOAD_CONFLICTS,
            "422": UPLOAD_INVALID,
        },
        "list_ods_raw_records": {"200": PROJECTION},
    }
    for path in document["paths"].values():
        for method in ("get", "post"):
            op = path.get(method)
            if op and op["operationId"] in examples:
                for status, values in examples[op["operationId"]].items():
                    media = op["responses"][status]["content"]["application/json"]
                    media["examples"] = deepcopy(values)


UPLOAD_ACCEPTED = {
    "partial": {
        "value": Success[UploadReceipt]
        .model_validate(
            {
                "code": "SUCCESS",
                "message": "已受理 1 个文件",
                "request_id": "sample",
                "data": {
                    "batch_id": "21",
                    "batch_no": "B20261218-0001",
                    "accepted_count": 1,
                    "duplicate_count": 1,
                    "rejected_count": 1,
                    "files": [
                        _DUPLICATE,
                        _REJECTED,
                        {"index": 2, "result": "ACCEPTED", "file_id": "31", "task_id": "61"},
                    ],
                },
            }
        )
        .model_dump(mode="json")
    }
}
UPLOAD_CONFLICTS = {
    "all_duplicate": {
        "value": UploadConflict(
            code="ODS_FILE_DUPLICATE",
            message="文件均已存在",
            data=None,
            request_id="sample",
            files=[
                _DUPLICATE,
                DuplicateFile(
                    index=1, result="DUPLICATE", existing_batch_id="12", existing_file_id="14"
                ),
            ],
        ).model_dump(mode="json")
    },
    "key_conflict": {
        "value": UploadConflict(
            code="ODS_IDEMPOTENCY_CONFLICT",
            message="相同幂等键的请求内容不同",
            data=None,
            request_id="sample",
        ).model_dump(mode="json", exclude_unset=True)
    },
}
UPLOAD_INVALID = {
    "all_invalid": {
        "value": UploadInvalid(
            code="ODS_INVALID_FILE",
            message="文件均无效",
            data=None,
            request_id="sample",
            files=[RejectedFile(index=0, result="REJECTED", reason_code="EMPTY_FILE"), _REJECTED],
        ).model_dump(mode="json")
    },
    "mixed_no_acceptance": {
        "value": UploadInvalid(
            code="ODS_INVALID_FILE",
            message="部分文件无效，其余已存在",
            data=None,
            request_id="sample",
            files=[_DUPLICATE, _REJECTED],
        ).model_dump(mode="json")
    },
    "invalid_parameter": {
        "value": UploadInvalid(
            code="COMMON_VALIDATION_ERROR",
            message="参数校验失败",
            data=None,
            request_id="sample",
        ).model_dump(mode="json", exclude_unset=True)
    },
}
PROJECTION = {
    "projection": {
        "summary": "请求第 3、1 列，按第 1、3 列返回。两个评分列按原列号区分。",
        "value": Success[RecordPage]
        .model_validate(
            {
                "code": "SUCCESS",
                "request_id": "sample",
                "message": "查询成功",
                "data": {
                    "sheet_id": "41",
                    "sheet_name": "评估",
                    "data_domain": "评估",
                    "headers": [
                        ["评估", None, None, "基础标识"],
                        ["评分", "备注", "评分", "脱敏患者编号"],
                    ],
                    "header_merges": ["A1:C1"],
                    "columns": [
                        {"column_no": 1, "category": "评估", "field_name": "评分"},
                        {"column_no": 3, "category": "评估", "field_name": "评分"},
                    ],
                    "items": [
                        {"id": "51", "row_no": 3, "raw_data": ["001", None]},
                        {"id": "52", "row_no": 4, "raw_data": ["", "3.20"]},
                    ],
                    "next_cursor": None,
                },
            }
        )
        .model_dump(mode="json", exclude_unset=True),
    }
}
