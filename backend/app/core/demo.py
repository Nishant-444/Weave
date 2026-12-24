"""Read-only demo mode: visitors can read and ask questions, but change nothing."""
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import get_settings

READ_METHODS = {"GET", "HEAD", "OPTIONS"}
CHAT_PATHS = {"/chat", "/api/chat"}
MAX_BODY_BYTES = 1024 * 1024  # far more than a question with its history needs


def is_allowed(method: str, path: str) -> bool:
    """Only reading and asking are allowed, so new endpoints are blocked by default."""
    return method in READ_METHODS or (method == "POST" and path in CHAT_PATHS)


def has_small_body(scope: Scope) -> bool:
    """Browsers always send the size, so a request that hides it is refused too."""
    size = Headers(scope=scope).get("content-length", "")
    return size.isdecimal() and int(size) <= MAX_BODY_BYTES


class DemoModeMiddleware:
    """Plain ASGI middleware, so that streamed answers pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = None
        if scope["type"] == "http" and get_settings().demo_mode:
            if not is_allowed(scope["method"], scope["path"]):
                response = JSONResponse({"detail": "This demo is read-only."}, status_code=403)
            elif scope["method"] == "POST" and not has_small_body(scope):
                response = JSONResponse({"detail": "The question is too large."}, status_code=413)
        await (response or self.app)(scope, receive, send)
