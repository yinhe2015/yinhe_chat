class ChatError(Exception):
    """Base error for chat operations."""


class APIError(ChatError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class NetworkError(ChatError):
    """The server could not be reached or the response timed out."""


class KeyConflict(ChatError):
    """Continuing with a different private key would break the account's E2EE."""
