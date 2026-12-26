from typing import Dict, Optional

from fastapi import HTTPException


class Refused(HTTPException):
    """An error with a code as well as a message, for when the page must do more than show the message."""

    def __init__(self, status_code: int, detail: str, code: str, headers: Optional[Dict[str, str]] = None) -> None:
        super().__init__(status_code, detail, headers)
        self.code = code
