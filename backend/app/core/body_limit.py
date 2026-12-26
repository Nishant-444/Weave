"""Refuses requests that are too large before they are read, because they would be held in memory."""
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import get_settings

MB = 1024 * 1024
MAX_BODY_BYTES = MB  # far more than a question needs
UPLOAD_PATHS = {"/upload", "/api/upload"}


def is_too_large(scope: Scope) -> bool:
    headers = Headers(scope=scope)
    size = headers.get("content-length")
    if size is None:
        # Browsers always send the size of a body, so a request that hides it is refused too
        return "transfer-encoding" in headers
    limit = MAX_BODY_BYTES
    if scope["path"] in UPLOAD_PATHS:
        limit += get_settings().max_upload_mb * MB  # the endpoint checks the file itself
    return not size.isdecimal() or int(size) > limit


class BodyLimitMiddleware:
    """Plain ASGI middleware, so that streamed answers pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and is_too_large(scope):
            message = "The request is too large."
            if scope["path"] in UPLOAD_PATHS:
                message = f"The file is too large. The limit is {get_settings().max_upload_mb} MB."
            await JSONResponse({"detail": message}, status_code=413)(scope, receive, send)
        else:
            await self.app(scope, receive, send)
