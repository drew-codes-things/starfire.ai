import httpx

from logging_setup import with_logged_addresses

NO_ANSWER_IN_TIME = "it did not answer in time"
NOBODY_THERE = "nothing answers at its address"
NEEDS_A_SCHEME = "its address has to start with http:// or https://"
UNREADABLE_ADDRESS = "its address cannot be read"
UNTRUSTED_CERTIFICATE = "its certificate isn't trusted"
UNSENDABLE_KEY = "a key or header saved for it holds a character that cannot be sent, such as a line break"
UNSENDABLE_TEXT = "the request holds text that is not valid Unicode"
CLOSED = "it closed the connection"
FAILED = "the connection failed"
REASONS_WITH_DETAIL = (NOBODY_THERE, UNTRUSTED_CERTIFICATE, FAILED)
CERTIFICATE_REFUSED = "CERTIFICATE_VERIFY_FAILED"
ILLEGAL_HEADER = "illegal header"
HEADER_ENCODING = "ascii"
UNBUILDABLE_REQUEST = (httpx.InvalidURL, UnicodeEncodeError)
CALL_ERRORS = (httpx.HTTPError, *UNBUILDABLE_REQUEST)


def _is_unsendable_header(error: Exception) -> bool:
    if isinstance(error, UnicodeEncodeError):
        return error.encoding == HEADER_ENCODING
    return isinstance(error, httpx.LocalProtocolError) and ILLEGAL_HEADER in str(error).lower()


def plain_connection_reason(error: Exception) -> str:
    if _is_unsendable_header(error):
        return UNSENDABLE_KEY
    if isinstance(error, UnicodeEncodeError):
        return UNSENDABLE_TEXT
    if isinstance(error, httpx.InvalidURL):
        return UNREADABLE_ADDRESS
    if isinstance(error, httpx.TimeoutException):
        return NO_ANSWER_IN_TIME
    if isinstance(error, httpx.UnsupportedProtocol):
        return NEEDS_A_SCHEME
    if CERTIFICATE_REFUSED in str(error):
        return UNTRUSTED_CERTIFICATE
    if isinstance(error, httpx.ConnectError):
        return NOBODY_THERE
    if isinstance(error, (httpx.RemoteProtocolError, httpx.NetworkError)):
        return CLOSED
    return FAILED


def connection_reason(error: Exception) -> str:
    reason = plain_connection_reason(error)
    detail = with_logged_addresses(error) if reason in REASONS_WITH_DETAIL else ""
    return f"{reason} ({detail})" if detail else reason
