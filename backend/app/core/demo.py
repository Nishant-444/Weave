"""Read-only demo mode: visitors can read and ask questions, but change nothing."""
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import get_settings

READ_METHODS = {"GET", "HEAD", "OPTIONS"}
CHAT_PATHS = {"/chat", "/api/chat"}


def is_allowed(method: str, path: str) -> bool:
    """Only reading and asking are allowed, so new endpoints are blocked by default."""
    return method in READ_METHODS or (method == "POST" and path in CHAT_PATHS)


class DemoModeMiddleware:
    """Plain ASGI middleware, so that streamed answers pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and get_settings().demo_mode
            and not is_allowed(scope["method"], scope["path"])
        ):
            response = JSONResponse({"detail": "This demo is read-only."}, status_code=403)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
