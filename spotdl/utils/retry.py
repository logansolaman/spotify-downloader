"""
Deciding which failures are worth waiting for.

YouTube answers a long download run with rate limits ("429 Too Many Requests"),
bot checks ("Sign in to confirm you're not a bot") and occasional server errors.
None of those mean the song is gone: waiting a minute and asking again usually
works. Other errors (a deleted video, a private video) never will, so they are
raised straight away instead of costing a minute per attempt.
"""

import logging
from typing import Any, List, Optional

__all__ = [
    "TRANSIENT_RETRY_ATTEMPTS",
    "TRANSIENT_RETRY_DELAY",
    "TRANSIENT_RETRY_BACKOFF",
    "cause_summary",
    "error_text",
    "is_transient_error",
    "retry_backoff",
    "retry_delays",
]

logger = logging.getLogger(__name__)

# How many times a song is tried in total, the pause before the first retry,
# and how much longer each later pause is.
TRANSIENT_RETRY_ATTEMPTS = 3
TRANSIENT_RETRY_DELAY = 60.0
TRANSIENT_RETRY_BACKOFF = 2.0

# Errors that mean "not now", not "never". Matched against the lowercased text
# of the error and of the errors it was caused by.
_TRANSIENT_MARKERS = (
    "429",
    "too many requests",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "not a bot",
    "sign in to confirm",
    "temporarily unavailable",
    "temporarily blocked",
    "try again later",
    "service unavailable",
    "internal server error",
    "bad gateway",
    "gateway timeout",
    "502",
    "503",
    "504",
    "timed out",
    "timeout",
    "connection reset",
    "connection aborted",
    "connection refused",
    "remotedisconnected",
    "remote end closed connection",
    "eof occurred",
    "unable to download webpage",
    "unable to download video data",
    "unable to connect",
    "unable to extract",
    # The Spotify metadata client says this when every one of its attempts
    # failed to reach the server (spotapi: "Failed to complete request.").
    # That is a network problem, not a song that has gone away.
    "failed to complete request",
    # Running out of file handles is the machine's limit, not the song's fault.
    # Sockets are now handed back as each song ends, so a wait and a retry can
    # succeed where it used to fail for good.
    "too many open files",
    # YouTube answers 403 when it rejects the media address it just handed out.
    # That is often momentary (a stale or signed-address problem) and the next
    # attempt usually gets a fresh one, so it is worth one retry rather than
    # being written off. The permanent list still wins: "video unavailable"
    # arrives together with it and settles the question.
    "http error 403",
)

# Errors that will fail again no matter how long we wait. Checked first, so a
# permanent problem is never mistaken for a temporary one.
_PERMANENT_MARKERS = (
    "no results found",
    "video unavailable",
    "this video is unavailable",
    "video is not available",
    "private video",
    "this video is private",
    "has been removed",
    "been terminated",
    "account associated with this video",
    "sign in to confirm your age",
    "age-restricted",
    "requested format is not available",
    "unsupported url",
    "is not a valid url",
    "members-only",
    "copyright",
)


def error_text(error: Any, max_depth: int = 5) -> str:
    """
    The text of an error together with the errors that caused it.

    The downloader wraps the real YouTube error in a general one
    ("YT-DLP download error - <url>"), so the useful words are one level down.

    ### Arguments
    - error: The exception to describe.
    - max_depth: How many causes to follow.

    ### Returns
    - Lowercased type names and messages, joined by " | ".
    """

    parts: List[str] = []
    seen: set = set()
    current: Any = error

    for _ in range(max_depth):
        if current is None or id(current) in seen:
            break

        seen.add(id(current))

        if isinstance(current, BaseException):
            parts.append(f"{type(current).__name__}: {current}")
            current = current.__cause__ or current.__context__
        else:
            parts.append(str(current))
            break

    return " | ".join(parts).lower()


def cause_summary(error: Any, max_depth: int = 5) -> str:
    """
    An error's message with the errors that caused it, for a single log line.

    The downloader wraps the real YouTube error in a general one, which hides
    the words that say why it failed. This keeps them.

    ### Arguments
    - error: The exception to describe.
    - max_depth: How many causes to follow.

    ### Returns
    - For example "YT-DLP download error - <url> (caused by: 429 Too Many Requests)".
    """

    parts: List[str] = []
    seen: set = set()
    current: Any = error

    for _ in range(max_depth):
        if current is None or id(current) in seen:
            break

        seen.add(id(current))

        if isinstance(current, BaseException):
            parts.append(f"{type(current).__name__}: {current}")
            current = current.__cause__ or current.__context__
        else:
            parts.append(str(current))
            break

    if not parts:
        return "unknown error"

    first, *rest = parts
    if not rest:
        return first

    return f"{first} (caused by: {' <- '.join(rest)})"


def is_transient_error(error: Any) -> bool:
    """
    Check whether an error is the kind that may pass on its own.

    ### Arguments
    - error: The exception raised while searching or downloading.

    ### Returns
    - True if the call is worth retrying after a pause, False otherwise.
    """

    text = error_text(error)

    if any(marker in text for marker in _PERMANENT_MARKERS):
        return False

    return any(marker in text for marker in _TRANSIENT_MARKERS)


def retry_delays(
    attempts: Optional[int] = None,
    base_delay: Optional[float] = None,
    backoff: Optional[float] = None,
) -> List[float]:
    """
    How long to pause before each retry.

    Left out, the module settings are used, read at the time of the call so
    they can be changed (a test, or a future command line option).

    ### Arguments
    - attempts: How many times a song is tried in total.
    - base_delay: Seconds before the first retry.
    - backoff: How much longer each later pause is.

    ### Returns
    - One delay per retry: for example [60.0, 120.0] for three attempts.
    """

    if attempts is None:
        attempts = TRANSIENT_RETRY_ATTEMPTS
    if base_delay is None:
        base_delay = TRANSIENT_RETRY_DELAY
    if backoff is None:
        backoff = TRANSIENT_RETRY_BACKOFF

    return [base_delay * (backoff**index) for index in range(max(attempts - 1, 0))]


def retry_backoff(
    attempt: int,
    base_delay: Optional[float] = None,
    backoff: Optional[float] = None,
    max_delay: float = 30.0,
) -> float:
    """
    A shorter pause for the metadata lookup's own quick retries.

    The downloader waits a long time between attempts (a minute or more),
    because a video has to be re-fetched. The metadata lookup inside one song
    is a single HTTP request that failed on the way out, so retrying it should
    be quick: the point is to space the attempts out enough that a momentary
    refusal clears, not to make the person wait.

    ### Arguments
    - attempt: Which retry this is, counting from 1.
    - base_delay: Seconds before the first retry.
    - backoff: How much longer each later pause is.
    - max_delay: The longest pause, so a bigger retry count stays quick.

    ### Returns
    - The number of seconds to wait.
    """

    if base_delay is None:
        base_delay = 1.0
    if backoff is None:
        backoff = 2.0

    delay = base_delay * (backoff ** max(attempt - 1, 0))

    return min(delay, max_delay)
