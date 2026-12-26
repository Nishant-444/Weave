"""Who is asking: turns a request into a caller, or refuses it with 401."""
import logging
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import jwt
from fastapi import HTTPException, Request, Response, status
from fastapi.routing import APIRoute

from app.core.config import get_settings
from app.core.errors import Refused
from app.core.guests import find_guest

logger = logging.getLogger("uvicorn.error")

CLOCK_DIFFERENCE_SECONDS = 5


class InvalidToken(Exception):
    """The token does not prove who is asking. The message says why, and is only for the log."""


@dataclass(frozen=True)
class Caller:
    owner_id: str
    is_guest: bool = False

    @property
    def guest_id(self) -> UUID:
        return UUID(self.owner_id.removeprefix("guest_"))


def verify_clerk_token(token: str) -> str:
    """Check a Clerk session token with Clerk's public key, and return the user ID."""
    settings = get_settings()
    if not settings.clerk_jwt_key or not settings.clerk_issuer:
        raise InvalidToken("CLERK_JWT_KEY or CLERK_ISSUER is not set")
    try:
        claims = jwt.decode(
            token,
            settings.clerk_jwt_key,
            algorithms=["RS256"],  # never taken from the token, which an attacker controls
            issuer=settings.clerk_issuer,
            leeway=CLOCK_DIFFERENCE_SECONDS,
            options={"require": ["exp", "nbf", "iss", "sub"]},
        )
    except (jwt.PyJWTError, ValueError) as e:
        raise InvalidToken(str(e)) from e
    if not claims["sub"]:
        raise InvalidToken("the user ID is empty")
    # The site the token was made for. Clerk leaves it out when the browser sent no Origin.
    site = claims.get("azp")
    if site and site not in settings.clerk_authorized_parties:
        raise InvalidToken(f"{site!r} is not in CLERK_AUTHORIZED_PARTIES")
    return claims["sub"]


def sign_in_required() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Please sign in.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def identify(request: Request) -> Caller:
    """The signed-in user or the guest, or 401. In local mode, always LOCAL_USER_ID."""
    local_user_id = get_settings().local_user_id
    if local_user_id:
        return Caller(local_user_id)

    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        try:
            return Caller(verify_clerk_token(token.strip()))
        except InvalidToken as e:
            logger.warning(f"Refused a sign-in token: {e}")

    guest_token = request.headers.get("x-guest-token")
    # Someone whose sign-in is refused must not silently continue as a guest
    if guest_token and not authorization:
        owner_id = await find_guest(guest_token)
        if owner_id:
            return Caller(owner_id, is_guest=True)
        # Expired guests are deleted, so an unknown token is almost always an expired one
        raise Refused(401, "Your trial has expired and its file is no longer available.", "guest_expired",
                      {"WWW-Authenticate": "Bearer"})
    raise sign_in_required()


async def current_caller(request: Request) -> Caller:
    """The dependency of every endpoint. Checks each request once."""
    if not hasattr(request.state, "caller"):
        request.state.caller = await identify(request)
    return request.state.caller


class CallerFirstRoute(APIRoute):
    """Checks the caller before the body is read, which FastAPI otherwise does afterwards.

    A large file can take longer to arrive than its token lasts, and a stranger's file should not be read at all.
    """

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def check_caller_first(request: Request) -> Response:
            await self.before_body(request, await current_caller(request))
            return await handler(request)

        return check_caller_first

    async def before_body(self, request: Request, caller: Caller) -> None:
        """For other checks that do not need the body."""


def warn_about_sign_in() -> None:
    settings = get_settings()
    has_clerk = settings.clerk_jwt_key and settings.clerk_issuer and settings.clerk_authorized_parties
    if not has_clerk and not settings.local_user_id:
        logger.warning(
            "Nobody can sign in. Set CLERK_JWT_KEY, CLERK_ISSUER and CLERK_AUTHORIZED_PARTIES, "
            "or LOCAL_USER_ID for local use without Clerk."
        )
    if has_clerk and settings.local_user_id:
        logger.warning(
            "LOCAL_USER_ID is set, so Clerk is not used: everyone who opens Weave shares the chats of "
            f"{settings.local_user_id}. Remove it to use Clerk."
        )
