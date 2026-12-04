"""
Module for interacting with Spotify API.
To use this module, you must have a Spotify API key and Spotify API secret.

```python
import spotdl.utils.spotify
spotify.Spotify.init(client_id, client_secret)
```
"""

import json
import logging
import time
from typing import Any, Callable, Dict, List, Optional

import requests
from spotipy import Spotify
from spotipy.cache_handler import CacheFileHandler, MemoryCacheHandler
from spotipy.oauth2 import SpotifyClientCredentials, SpotifyOAuth
from SpotipyFree import Spotify as FreeSpotify

from spotdl.utils.config import get_cache_path, get_spotify_cache_path
from spotdl.utils.retry import retry_backoff

__all__ = [
    "SpotifyError",
    "SpotifyClient",
    "save_spotify_cache",
    "is_rate_limit_error",
    "call_with_retries",
    "all_artist_albums",
    "quiet_secret_lookup",
]

logger = logging.getLogger(__name__)

# A long playlist or a big artist discography asks Spotify for hundreds of pages.
# Spotify starts answering with HTTP 429 ("too many requests") when they arrive
# too quickly, so calls are retried with an increasing delay instead of failing.
RATE_LIMIT_ATTEMPTS = 5
RATE_LIMIT_BASE_DELAY = 1.0

_RATE_LIMIT_MARKERS = (
    "429",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
)

# The free client asks a small web server for the current "secret" it needs to
# log in to Spotify. When that server cannot be reached, the client prints a
# red error and quietly uses a built-in secret instead -- and it prints it again
# on the next attempt, because it does not remember that it failed. A long run
# therefore repeats both the message and the wait. This is how long a failure is
# remembered before trying the network again.
SECRET_LOOKUP_RETRY_SECONDS = 15 * 60

_SECRET_FAILURE_PREFIX = "failed to fetch secrets"


def quiet_secret_lookup() -> None:
    """
    Stop the free Spotify client from repeating a loud, slow secret lookup.

    The client (spotapi) fetches a login secret from the network. If that fails
    it prints

        Failed to fetch secrets: ... Falling back to default secret.

    and carries on -- nothing is broken, and no song needs to be skipped. Two
    things are still wrong with it: the message is alarming enough that it looks
    like the reason a download stopped, and because the failure is not
    remembered, every later attempt waits on the network again (up to five
    seconds each).

    This sends that one message to the log at debug level instead, and remembers
    the failure so the following songs reuse the fallback straight away.

    Safe to call more than once, and does nothing if the client is not
    installed or has changed shape.
    """

    try:
        # pylint: disable=import-outside-toplevel
        import spotapi.client as spotapi_client
        from spotapi.utils.logger import Logger as SpotapiLogger
    except ImportError:  # pragma: no cover - spotapi is an install dependency
        return

    if getattr(spotapi_client, "_spotdl_secret_lookup_quiet", False):
        return

    original_lookup = getattr(spotapi_client, "get_latest_totp_secret", None)
    if original_lookup is None:
        return

    failure = {"seen": False}

    def route_message(message: str, **extra: Any) -> Any:
        """Keep other client errors visible; send only this one to debug."""

        if str(message).lower().startswith(_SECRET_FAILURE_PREFIX):
            failure["seen"] = True
            logger.debug(
                "Login secret unavailable, using the built-in one: %s", message
            )
            return None

        return original_error(message, **extra)

    original_error = SpotapiLogger.error

    def lookup_once() -> Any:
        """Ask for the secret, remembering a failure so it is not repeated."""

        failure["seen"] = False
        result = original_lookup()

        if failure["seen"]:
            # The client does not cache a failure, so the next call would wait
            # on the network again. Store the fallback it just returned in the
            # cache the client already uses, so later songs get it instantly.
            try:
                spotapi_client._secret_cache = result  # pylint: disable=W0212
                spotapi_client._cache_expiry = (  # pylint: disable=W0212
                    time.time() + SECRET_LOOKUP_RETRY_SECONDS
                )
            except Exception:  # pylint: disable=broad-except
                pass

        return result

    SpotapiLogger.error = staticmethod(route_message)
    spotapi_client.get_latest_totp_secret = lookup_once
    spotapi_client._spotdl_secret_lookup_quiet = True  # pylint: disable=W0212



def is_rate_limit_error(error: BaseException) -> bool:
    """
    Check whether an exception is Spotify refusing a request for arriving too quickly.

    ### Arguments
    - error: The exception raised by the Spotify client.

    ### Returns
    - True if the error looks like a rate limit, False otherwise.
    """

    text = f"{type(error).__name__}: {error}".lower()

    return any(marker in text for marker in _RATE_LIMIT_MARKERS)


def call_with_retries(
    func: Callable[..., Any],
    /,
    *args: Any,
    attempts: int = RATE_LIMIT_ATTEMPTS,
    base_delay: float = RATE_LIMIT_BASE_DELAY,
    sleep: Callable[[float], None] = time.sleep,
    **kwargs: Any,
) -> Any:
    """
    Call a Spotify client method, retrying it when Spotify rate limits it.

    Errors that are not rate limits are raised straight away, so real problems
    (a wrong id, a deleted playlist) are never hidden behind retries.

    ### Arguments
    - func: The client method to call.
    - args: Positional arguments for `func`.
    - attempts: How many times to try in total.
    - base_delay: Seconds to wait before the first retry; doubles after that.
    - sleep: The function used to wait, replaced in tests.
    - kwargs: Keyword arguments for `func`.

    ### Returns
    - Whatever `func` returns.
    """

    last_error: Optional[BaseException] = None

    for attempt in range(max(attempts, 1)):
        try:
            return func(*args, **kwargs)
        except Exception as error:  # pylint: disable=W0718
            last_error = error
            if not is_rate_limit_error(error) or attempt == attempts - 1:
                raise

            delay = base_delay * (2**attempt)
            logger.warning(
                "Spotify rate limited us, retrying in %.1fs (attempt %s/%s)",
                delay,
                attempt + 1,
                attempts,
            )
            sleep(delay)

    # Unreachable: the loop either returns or raises
    raise last_error  # type: ignore[misc]


def _artist_id_from_url(url: str) -> str:
    """
    Pull the bare artist id out of an artist URL or uri.

    ### Arguments
    - url: An artist URL, a `spotify:artist:...` uri or a bare id.

    ### Returns
    - The artist id.
    """

    if "artist:" in url:
        return url.split("artist:")[-1].split("?")[0].strip("/")

    return url.rstrip("/").split("?")[0].split("/")[-1]


def _free_artist_albums(
    client: Any, url: str, include_groups: str
) -> List[Dict[str, Any]]:
    """
    Fetch every release of an artist through the free (spotapi) client.

    The free client's `artist_albums()` reads a single overview response that
    Spotify caps per section, so a prolific artist silently loses releases.
    `paginate_artist_discography()` walks the discography query to the end
    instead, so it is used here.

    ### Arguments
    - client: The free Spotify client.
    - url: The artist URL.
    - include_groups: Comma separated groups to include.

    ### Returns
    - The albums, each as a Spotify album object.
    """

    # Imported lazily: only the free client needs spotapi
    import spotapi  # pylint: disable=import-outside-toplevel

    artist_id = _artist_id_from_url(url)
    wanted = {
        group.strip().removesuffix("s") for group in include_groups.split(",")
    }

    sections = [
        section
        for section in ("albums", "singles", "compilations")
        if section.removesuffix("s") in wanted
    ]

    artist_api = spotapi.Artist()

    release_ids: List[str] = []
    seen: set = set()

    for section in sections:
        # Each yielded page holds release groups; a group can hold several
        # releases (a single plus its b-sides, for example).
        for page in call_with_retries(
            lambda: list(artist_api.paginate_artist_discography(
                artist_id, section=section
            ))
        ):
            for group in page:
                for release in (group.get("releases") or {}).get("items") or []:
                    release_id = release.get("id")
                    if release_id and release_id not in seen:
                        seen.add(release_id)
                        release_ids.append(release_id)

    return [call_with_retries(client.album, release_id) for release_id in release_ids]


def all_artist_albums(
    client: Any,
    url: str,
    include_groups: str = "album,single,compilation",
    page_size: int = 50,
) -> List[Dict[str, Any]]:
    """
    Get every album of an artist, following pagination to the end.

    Used instead of `client.artist_albums()` on its own: that returns one page
    and, with the free client, a page that never reports a next one. A long
    discography would therefore be silently cut short.

    ### Arguments
    - client: The active Spotify client.
    - url: The artist URL.
    - include_groups: Comma separated groups to include.
    - page_size: How many releases to ask for per page.

    ### Returns
    - Every album of the artist.
    """

    if not SpotifyClient.is_using_official_api():
        return _free_artist_albums(client, url, include_groups)

    page = call_with_retries(
        client.artist_albums,
        url,
        limit=page_size,
        offset=0,
        include_groups=include_groups,
    )

    albums: List[Dict[str, Any]] = list(page.get("items") or [])

    while page.get("next"):
        page = call_with_retries(client.next, page)

        # Failed to get the next page, keep what we have
        if not page:
            break

        albums.extend(page.get("items") or [])

    return albums


OFFICIAL_API_ONLY_OPTIONS = {
    "auth_token": "--auth-token",
    "user_auth": "--user-auth",
    "use_cache_file": "--use-cache-file",
}


class SpotifyError(Exception):
    """
    Base class for all exceptions related to SpotifyClient.
    """


class _OfficialSpotifyClient(Spotify):
    """
    Spotipy-backed Spotify client used when the official API is requested.
    """

    cache: Dict[str, Optional[Dict]] = {}

    @classmethod
    def init(
        cls,
        client_id: str,
        client_secret: str,
        user_auth: bool = False,
        no_cache: bool = False,
        headless: bool = False,
        max_retries: int = 3,
        use_cache_file: bool = False,
        auth_token: Optional[str] = None,
        cache_path: Optional[str] = None,
    ) -> "_OfficialSpotifyClient":
        """
        Initializes the official SpotifyClient implementation.
        """

        credential_manager = None

        cache_handler = (
            CacheFileHandler(cache_path or get_cache_path())
            if not no_cache
            else MemoryCacheHandler()
        )
        if user_auth:
            credential_manager = SpotifyOAuth(
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri="http://127.0.0.1:9900/",
                scope="user-library-read,user-follow-read,playlist-read-private",
                cache_handler=cache_handler,
                open_browser=not headless,
            )
        else:
            credential_manager = SpotifyClientCredentials(
                client_id=client_id,
                client_secret=client_secret,
                cache_handler=cache_handler,
            )

        if auth_token is not None:
            credential_manager = None

        client = cls(
            auth=auth_token,
            auth_manager=credential_manager,
            status_forcelist=(429, 500, 502, 503, 504, 404),
        )
        client.user_auth = user_auth
        client.no_cache = no_cache
        client.max_retries = max_retries
        client.use_cache_file = use_cache_file

        cache_file_loc = get_spotify_cache_path()
        if use_cache_file and cache_file_loc.exists():
            with open(cache_file_loc, "r", encoding="utf-8") as cache_file:
                client.cache = json.load(cache_file)
        elif use_cache_file:
            with open(cache_file_loc, "w", encoding="utf-8") as cache_file:
                json.dump(client.cache, cache_file)

        return client

    def _get(self, url, args=None, payload=None, **kwargs):
        """
        Overrides the get method of the SpotifyClient.
        Allows us to cache requests.
        """

        use_cache = not self.no_cache  # type: ignore # pylint: disable=E1101

        if args:
            kwargs.update(args)

        cache_key = None
        if use_cache:
            key_obj = dict(kwargs)
            key_obj["url"] = url
            key_obj["data"] = json.dumps(payload)
            cache_key = json.dumps(key_obj)
            if cache_key is None:
                cache_key = url
            if self.cache.get(cache_key) is not None:
                return self.cache[cache_key]

        response = None
        retries = self.max_retries  # type: ignore # pylint: disable=E1101
        while response is None:
            try:
                response = self._internal_call("GET", url, payload, kwargs)
            except (requests.exceptions.Timeout, requests.ConnectionError) as exc:
                retries -= 1
                if retries <= 0:
                    raise exc

                # Pause before asking again. Without this the attempts went
                # back to back, so when Spotify was throttling or refusing the
                # connection every song failed instantly and the errors came
                # out as one solid block. A pause is what lets that clear so
                # the songs after it can go through.
                time.sleep(
                    retry_backoff(self.max_retries - retries)  # type: ignore
                )

        if use_cache and cache_key is not None:
            self.cache[cache_key] = response

        return response


def _init_official_spotify_client(**kwargs) -> _OfficialSpotifyClient:
    """
    Initialize the official Spotipy client.
    """

    return _OfficialSpotifyClient.init(**kwargs)


def _init_free_spotify_client(**kwargs) -> Any:
    """
    Initialize the default SpotipyFree client.
    """

    return FreeSpotify(**kwargs)


class SpotifyClient:
    """
    Runtime-selected Spotify client facade.
    """

    _instance: Optional[Any] = None
    _use_official_api = False

    def __new__(cls):
        """
        Return the initialized Spotify client implementation.
        """

        if cls._instance is None:
            raise SpotifyError(
                "Spotify client not created. Call SpotifyClient.init"
                "("
                "client_id, client_secret, user_auth=False, no_cache=False, "
                "headless=False, max_retries=3, use_cache_file=False, "
                "use_official_api=False, auth_token=None, cache_path=None"
                ") first."
            )

        return cls._instance

    def __getattr__(self, name: str) -> Any:
        """
        The selected backend provides Spotify API methods at runtime.
        """

        raise AttributeError(name)

    @classmethod
    def is_using_official_api(cls) -> bool:
        """
        Returns whether the active client uses the official Spotify Web API.
        """

        return cls._use_official_api

    @classmethod
    def init(
        cls,
        client_id: str,
        client_secret: str,
        user_auth: bool = False,
        no_cache: bool = False,
        headless: bool = False,
        max_retries: int = 3,
        use_cache_file: bool = False,
        use_official_api: bool = False,
        auth_token: Optional[str] = None,
        cache_path: Optional[str] = None,
    ) -> Any:
        """
        Initializes the selected SpotifyClient implementation.
        """

        if cls._instance is not None:
            raise SpotifyError("A spotify client has already been initialized")

        kwargs = {
            "client_id": client_id,
            "client_secret": client_secret,
            "user_auth": user_auth,
            "no_cache": no_cache,
            "headless": headless,
            "max_retries": max_retries,
            "use_cache_file": use_cache_file,
            "auth_token": auth_token,
            "cache_path": cache_path,
        }

        official_only_options = [
            option for key, option in OFFICIAL_API_ONLY_OPTIONS.items() if kwargs[key]
        ]
        if official_only_options and not use_official_api:
            logger.info(
                "Using the official Spotify Web API because %s %s requested.",
                ", ".join(official_only_options),
                "was" if len(official_only_options) == 1 else "were",
            )
            use_official_api = True

        if use_official_api:
            cls._instance = _init_official_spotify_client(**kwargs)
        else:
            # Only the free client fetches a login secret from the network.
            # Quiet its repeated warning before the first request is made.
            quiet_secret_lookup()
            cls._instance = _init_free_spotify_client(**kwargs)

        cls._use_official_api = use_official_api

        return cls._instance


def save_spotify_cache(cache: Dict[str, Optional[Dict]]):
    """
    Saves the Spotify cache to a file when the official API client is active.

    ### Arguments
    - cache: The cache to save.
    """

    if not SpotifyClient.is_using_official_api():
        return

    cache_file_loc = get_spotify_cache_path()

    logger.debug("Saving Spotify cache to %s", cache_file_loc)

    cache = {
        key: value
        for key, value in cache.items()
        if value is not None and "tracks/" in key
    }

    with open(cache_file_loc, "w", encoding="utf-8") as cache_file:
        json.dump(cache, cache_file)
