# error code
TIMEOUT = "TIMEOUT"
NETWORK_ERROR = "NETWORK_ERROR"
HTTP_429 = "HTTP_429"
HTTP_4XX = "HTTP_4XX"
HTTP_5XX = "HTTP_5XX"
NOT_FOUND = "NOT_FOUND"
INVALID_RESPONSE = "INVALID_RESPONSE"
REQUEST_ERROR = "REQUEST_ERROR"
INVALID_ID = "INVALID_ID"
CORRUPT_SOURCE = "CORRUPT_SOURCE"
CORE_FILE_TOO_LARGE = "CORE_FILE_TOO_LARGE"
ARCHIVE_HASH_MISMATCH = "archive_hash_mismatch"
SOURCE_ARCHIVE_TOO_LARGE = "SOURCE_ARCHIVE_TOO_LARGE"
UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"

class CrawlError(Exception):
    """Base crawler error with a stable error code and optional HTTP status."""

    def __init__(self, message, error_code, status_code=None):
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code


class NetworkError(CrawlError):
    def __init__(self, message="Network connection failed"):
        super().__init__(message, "NETWORK_ERROR")


class RequestTimeoutError(CrawlError):
    def __init__(self, message="Request timed out"):
        super().__init__(message, "TIMEOUT")


class RateLimitError(CrawlError):
    def __init__(self, message="API rate limit exceeded"):
        super().__init__(message, "HTTP_429", 429)


class ServerError(CrawlError):
    def __init__(self, status_code):
        super().__init__(f"Server returned HTTP {status_code}", "HTTP_5XX", status_code)


class ClientError(CrawlError):
    def __init__(self, status_code):
        code = "NOT_FOUND" if status_code == 404 else "HTTP_4XX"

        super().__init__(f"Client error: HTTP {status_code}", code, status_code)


class InvalidResponseError(CrawlError):
    def __init__(self, message="Invalid API response"):
        super().__init__(message, "INVALID_RESPONSE")


class RequestError(CrawlError):
    def __init__(self, message="Unexpected HTTP request error"):
        super().__init__(message, "REQUEST_ERROR")
