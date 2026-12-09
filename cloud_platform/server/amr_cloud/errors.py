from __future__ import annotations

import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class CloudError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        self.status, self.code, self.message, self.details = status, code, message, details
        super().__init__(message)


def error_response(status: int, code: str, message: str, request_id: str, details=None):
    return JSONResponse(status_code=status, content={"error": {
        "code": code, "message": message, "details": details, "request_id": request_id,
    }})


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(CloudError)
    async def cloud_error(_: Request, exc: CloudError):
        return error_response(exc.status, exc.code, exc.message, str(uuid.uuid4()), exc.details)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException):
        code = {401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 413: "MAP_TOO_LARGE"}.get(exc.status_code, "INTERNAL")
        return error_response(exc.status_code, code, str(exc.detail), str(uuid.uuid4()))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        fields = {".".join(str(x) for x in e["loc"][1:]): e["msg"] for e in exc.errors()}
        return error_response(422, "VALIDATION_ERROR", "请求字段校验失败", str(uuid.uuid4()), {"fields": fields})

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        import logging
        logging.getLogger("amr_cloud").exception("unhandled request error: %s", request.url.path, exc_info=exc)
        return error_response(500, "INTERNAL", "服务内部错误", str(uuid.uuid4()))
