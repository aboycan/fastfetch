"""Error hierarchy shared by every engine.

Each error carries a category so the GUI can show an actionable message and
the manager can decide whether an automatic retry makes sense.
"""

from __future__ import annotations

from enum import Enum


class ErrorCategory(str, Enum):
    NETWORK = "network"
    HTTP = "http"
    SERVER = "server"
    RANGE = "range"
    REMOTE_CHANGED = "remote_changed"
    FILESYSTEM = "filesystem"
    DISK_FULL = "disk_full"
    VALIDATION = "validation"
    INTEGRITY = "integrity"
    EXTRACTOR = "extractor"
    AUTH = "auth"
    UNSUPPORTED = "unsupported"
    RESTRICTED = "restricted"
    CONVERSION = "conversion"
    DEPENDENCY = "dependency"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class FastFetchError(Exception):
    category: ErrorCategory = ErrorCategory.UNKNOWN
    retryable: bool = False

    def __init__(self, message: str, *, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint

    def user_message(self) -> str:
        return f"{self.message} {self.hint}" if self.hint else self.message


class URLValidationError(FastFetchError):
    category = ErrorCategory.VALIDATION


class NetworkError(FastFetchError):
    category = ErrorCategory.NETWORK
    retryable = True


class HTTPStatusError(FastFetchError):
    category = ErrorCategory.HTTP

    def __init__(self, status: int, message: str | None = None, *,
                 retry_after: float | None = None, hint: str | None = None):
        super().__init__(message or f"Server responded with HTTP {status}.", hint=hint)
        self.status = status
        self.retry_after = retry_after
        self.retryable = status in (408, 425, 429, 500, 502, 503, 504)
        if status >= 500:
            self.category = ErrorCategory.SERVER
        elif status in (401, 403):
            self.category = ErrorCategory.AUTH


class RangeNotSupportedError(FastFetchError):
    """The server ignored or mishandled a byte-range request."""

    category = ErrorCategory.RANGE


class RemoteChangedError(FastFetchError):
    category = ErrorCategory.REMOTE_CHANGED


class ShortReadError(NetworkError):
    """The connection ended before the requested bytes arrived."""


class DiskFullError(FastFetchError):
    category = ErrorCategory.DISK_FULL


class FileSystemError(FastFetchError):
    category = ErrorCategory.FILESYSTEM


class IntegrityError(FastFetchError):
    category = ErrorCategory.INTEGRITY


class ExtractorError(FastFetchError):
    category = ErrorCategory.EXTRACTOR


class UnsupportedURLError(FastFetchError):
    category = ErrorCategory.UNSUPPORTED


class RestrictedContentError(FastFetchError):
    category = ErrorCategory.RESTRICTED


class AuthenticationError(FastFetchError):
    category = ErrorCategory.AUTH


class ConversionError(FastFetchError):
    category = ErrorCategory.CONVERSION


class DependencyMissingError(FastFetchError):
    category = ErrorCategory.DEPENDENCY


class DuplicateDownloadError(FastFetchError):
    category = ErrorCategory.VALIDATION

    def __init__(self, existing_id: int, message: str | None = None):
        super().__init__(message or f"This URL is already in the download list (#{existing_id}).",
                         hint="Enable 'allow duplicates' to add it again.")
        self.existing_id = existing_id


def categorize_exception(exc: BaseException) -> ErrorCategory:
    if isinstance(exc, FastFetchError):
        return exc.category
    if isinstance(exc, OSError):
        return ErrorCategory.FILESYSTEM
    return ErrorCategory.UNKNOWN


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, FastFetchError):
        return exc.retryable
    return isinstance(exc, (TimeoutError, ConnectionError))
