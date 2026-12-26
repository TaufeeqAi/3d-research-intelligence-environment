"""The answer to an error nobody expected: a problem document that says nothing about the inside.

Domain errors have their own handler (errors.py). Anything else is a defect. It is logged with
its traceback under the request's id, and the caller gets a 500 that is safe to show. Without
this, the framework answers with plain text from outside the CORS middleware, which a browser
reports as a network failure.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import problem_response
from app.api.schemas import Problem
from app.core.logging import get_logger

logger = get_logger(__name__)

UNEXPECTED = Problem(
    title="Internal error",
    status=500,
    detail="The server could not complete the request. The error was recorded under the request "
    "id of this response.",
    code="internal_error",
)


class UnexpectedErrorMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def noting_start(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, noting_start)
        except Exception:
            if started:  # too late for another answer; the server closes the connection
                raise
            logger.exception("http.unexpected_error", path=scope.get("path"))
            await problem_response(UNEXPECTED)(scope, receive, send)
