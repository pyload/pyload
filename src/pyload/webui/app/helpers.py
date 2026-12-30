import json
import math
import os
import time
from functools import wraps
from urllib.parse import urljoin, urlparse, urlsplit

import flask
import flask_themes2
import werkzeug.routing

from pyload.core.api import Perms, Role, has_permission
from pyload.core.utils.web.check import is_loopback_address

from .extensions import csrf


class JSONEncoder(json.JSONEncoder):
    def default(self, obj):
        try:
            return dict(obj)
        except TypeError:
            pass
        return super().default(obj)


try:
    JSONProviderBase = flask.json.provider.JSONProvider
except AttributeError:
    pass
else:
    class JSONProvider(JSONProviderBase):
        def dumps(self, obj, **kwargs):
            return json.dumps(obj, **kwargs, cls=JSONEncoder)

        def loads(self, s, **kwargs):
            return json.loads(s, **kwargs)


def is_safe_url(location):
    """
    Checks if a redirect target is safe (same origin or safe relative path).
    Prevents open redirects.
    """
    if not location or not isinstance(location, str):
        return False

    # Strip dangerous leading whitespace/control characters (tabs, newlines, etc.)
    # This mitigates CVE-2023-24329 and similar parser bypasses
    location = location.lstrip(" \t\n\r\x0b\x0c")

    # Handle empty or obviously bad input like protocol-relative
    if not location or location.startswith('//'):
        return False

    # Use urljoin against the current host_url to resolve relatives
    # This ensures relative paths stay on-origin
    base_url = flask.request.host_url.rstrip('/') + '/'  # Ensure trailing slash for correct joining
    test_url = urljoin(base_url, location)

    # Parse both the base and the resolved test URL
    base_parsed = urlparse(base_url)
    test_parsed = urlparse(test_url)

    # Additional safety: re-parse with urlsplit for scheme edge cases
    test_split = urlsplit(test_url)

    # Strict checks:
    # 1. Scheme must be http or https (or empty for relative) and match the original scheme
    # 2. Netloc (host + port) must match the application's host
    if test_parsed.scheme not in ('', 'http', 'https'):
        return False

    # If there's a protocol (scheme) but no host (netloc), it's likely malformed
    if test_split.scheme and not test_split.netloc:
        return False

    # Reject if netloc differs (this catches absolute external URLs)
    if test_parsed.netloc and test_parsed.netloc != base_parsed.netloc:
        return False

    if test_split.scheme:
        # Extra hardening: ensure the final path doesn't contain dangerous schemes in edge cases
        if test_split.scheme not in ('http', 'https'):
            return False

        # Reject if scheme differs (this catches explicit cross protocol)
        if test_split.scheme != base_parsed.scheme:
            return False

    return True

def get_redirect_url(fallback=None):
    next_arg = flask.request.values.get("next")
    redirect_url = flask.url_for(fallback)
    if next_arg and next_arg != "login":  # don't redirect to same location
        try:
            redirect_url = flask.url_for(f"app.{next_arg}")
        except werkzeug.routing.BuildError:
            pass

    return urljoin(flask.request.url_root, redirect_url)


def render_base(messages):
    return render_template("base.html", messages=messages)


def clear_session(session=flask.session, permanent=True):
    session.permanent = bool(permanent)
    session.clear()
    # session.modified = True


def clear_all_user_sessions(username):
    if flask.has_request_context() and flask.session.get("name") == username:
        clear_session()

    session_dir = flask.current_app.config["SESSION_FILE_DIR"]
    serializer = flask.current_app.session_interface.serializer
    sessions_cleared = 0

    def _read_session_file(filepath):
        with open(filepath, "rb") as f:
            timeout_bytes = f.read(4)
            if len(timeout_bytes) != 4:
                raise ValueError(f"Invalid session file header: {filepath}")
            return serializer.decode(f.read())

    try:
        entries = os.scandir(session_dir)
    except FileNotFoundError:
        return sessions_cleared

    with entries:
        for entry in entries:
            if not entry.is_file(follow_symlinks=False):
                continue
            filepath = entry.path
            session_info = _read_session_file(filepath)
            if isinstance(session_info, dict) and session_info.get("name") == username:
                os.remove(filepath)
                sessions_cleared += 1

    return sessions_cleared


def current_theme_id():
    api = flask.current_app.config["PYLOAD_API"]
    return api.get_config_value("webui", "theme").lower()


#: tries to serve the file from the static directory of the current theme otherwise fallback to builtin one
def static_file_url(filename):
    themeid = current_theme_id()
    try:
        url = flask_themes2.static_file_url(themeid, filename)
    except KeyError:
        url = flask.url_for("static", filename=filename)
    return url


def theme_template(filename):
    return flask.url_for("app.web", filename=filename)


#: tries to render the template of the current theme otherwise fallback to builtin template
def render_template(template, **context):
    themeid = current_theme_id()
    return flask_themes2.render_theme_template(themeid, template, **context)


def parse_permissions(session=flask.session):
    perms = {x.name: False for x in Perms}
    perms["ADMIN"] = False
    perms["is_admin"] = False

    if not session.get("authenticated", False):
        return perms

    perms["ANY"] = True
    if session.get("role") == Role.ADMIN:
        for key in perms.keys():
            perms[key] = True

    elif session.get("perms"):
        p = session.get("perms")
        perms.update(get_permission(p))

    return perms


def permlist():
    return [x.name for x in Perms if x.name != "ANY"]


def get_permission(userperms):
    """
    Returns a dict with permission key.

    :param userperms: permission bits
    """
    return {
        name: has_permission(userperms, getattr(Perms, name).value)
        for name in permlist()
    }


def set_permission(perms):
    """
    generates permission bits from dictionary.

    :param perms: dict
    """
    permission = 0
    for name in permlist():
        if name.startswith("_"):
            continue

        if name in perms and perms[name]:
            permission |= getattr(Perms, name)

    return permission


def set_session(user_info, session=flask.session, permanent=True):
    session.permanent = bool(permanent)
    session.update(
        {
            "authenticated": True,
            "id": user_info["id"],
            "name": user_info["name"],
            "role": user_info["role"],
            "perms": user_info["permission"],
            "template": user_info["template"],
        }
    )
    # session.modified = True
    return session


# TODO: Recheck...
def parse_userdata(session=flask.session):
    return {
        "name": session.get("name", "Anonymous"),
        "is_admin": session.get("role", 1) == 0,
        "is_authenticated": session.get("authenticated", False),
    }


def apiver_check(func):
    # if no apiver is provided assumes latest
    @wraps(func)
    def wrapper(*args, **kwargs):
        api = flask.current_app.config["PYLOAD_API"]
        core_apiver = api.__version__
        if int(kwargs.get("apiver", core_apiver).strip("v")) < core_apiver:
            return "Obsolete API", 404
        return func(*args, **kwargs)

    return wrapper


def is_authenticated(session=flask.session):
    api = flask.current_app.config["PYLOAD_API"]
    user = session.get("name")
    authenticated = session.get("authenticated", False)

    return authenticated and api.user_exists(user)


def config_check(config_key: list[str], not_found_msg: str = "Not Found"):
    """
    Decorator factory: Checks [config_key] config value and aborts with 404 if False.

    :param config_key: The config key to check (e.g., ["ClickNLoad", "enabled", "plugin"]).
    :param not_found_msg: Custom message for the 404 response.
    :return: A decorator to wrap view functions.
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            api = flask.current_app.config["PYLOAD_API"]
            if not api.get_config_value(*config_key):
                return not_found_msg, 404
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def is_loopback_request(request=flask.request, check_source=True):
    if check_source:
        if any(
            request.headers.get(header)
            for header in ("X-Forwarded-For", "X-Real-IP", "Forwarded")
        ):
            return False

    return is_loopback_address(get_client_ip(request, ignore_proxyfix=True))


def get_client_ip(request=flask.request, ignore_proxyfix=False):
    remote_addr = request.remote_addr or "unknown"

    if ignore_proxyfix:
        # Return the TCP peer address before any trusted-proxy middleware rewrites it.
        proxy_fix_original = request.environ.get("werkzeug.proxy_fix.orig", {})
        return proxy_fix_original.get("REMOTE_ADDR", remote_addr)

    # Return the peer address resolved by the configured trusted-proxy middleware.
    return remote_addr


def login_required(perm):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            s = flask.session
            #: already authenticated?
            if is_authenticated(s):
                perms = parse_permissions(s)
                if perm not in perms or not perms[perm]:
                    response = "Forbidden", 403
                else:
                    response = func(*args, **kwargs)

            else:
                clear_session(s)
                if flask.request.headers.get("X-Requested-With") == "XMLHttpRequest":
                    response = "Forbidden", 403

                else:
                    location = flask.url_for(
                        "app.login",
                        next=flask.request.endpoint.split(".")[-1]
                    )
                    response = flask.redirect(location)

            return response

        return wrapper

    return decorator


def apikey_auth(func):
    """
    Decorator that handles API authentication with automatic CSRF exemption.
    If API authentication is provided using API key, it will:
    1. Authenticate using the API credentials
    2. Store user info in flask.g
    3. Not create or use sessions

    If no API key is provided, it will use session-based authentication.

    Note: This decorator automatically makes the endpoint CSRF exempt to allow API access.
    """

    # Apply CSRF exemption at decoration time
    decorated = csrf_exempt(func)

    @wraps(func)  # Keep the original function's metadata
    def decorated_function(*args, **kwargs):
        api = flask.current_app.config["PYLOAD_API"]
        log = flask.current_app.logger

        client_ip = get_client_ip()

        # Check for API key in header
        api_key = flask.request.headers.get("X-API-Key", None)
        if api_key is not None:
            error = "Invalid API key"
            if api_key.startswith("pl_"):
                # Look up the API key in the database (with TTL cache)
                key_info = api.check_apikey(api_key)
                if key_info["success"]:
                    # Get user info from the user_id in the key
                    user_id = key_info["data"]["user_id"]
                    key_name = key_info["data"]["name"]
                    user_data = api.pyload.db.get_user_by_id(user_id)
                    if user_data:
                        now = int(time.time() * 1000)
                        last_used = key_info["data"]["last_used"]
                        user_info = {
                            "id": user_id,
                            "name": user_data["name"],
                            "role": user_data["role"],
                            "permission": user_data["permission"],
                        }
                        flask.g.user_info = user_info
                        # Log if it has not been used for more than 1 hour
                        if now >= last_used + 3_600_000:
                            log.info(f"API authentication successful for user '{user_info['name']}' using the '{key_name}' API key [CLIENT: {client_ip}]")
                        return decorated(*args, **kwargs)
                else:
                    error = key_info["error"]

            # Log failed API key authentication
            log_api_key = f"{api_key[:4]}********{api_key[-4:]}" if len(api_key) > 8 else "*" * 8
            log.error(f"API authentication failed using API key {log_api_key} [CLIENT: {client_ip}]")
            return flask.json.jsonify({"error": error}), 401

        else:
            # No API auth - still use the decorated function but rely on session auth
            s = flask.session
            if is_authenticated(s):
                csrf.protect()
                user_info = {
                    "id": s["id"],
                    "name": s["name"],
                    "role": s["role"],
                    "permission": s["perms"],
                }
                flask.g.user_info = user_info
                return decorated(*args, **kwargs)
            else:
                user = s.get("name", "unknown")
                # Sanitize username for logging
                sanitized_user = user.replace("\n", "\\n").replace("\r", "\\r")
                log.error(f"API authentication failed for user '{sanitized_user}' using session [CLIENT: {client_ip}]")
                return flask.json.jsonify({"error": "Invalid API credentials"}), 401

    return decorated_function


DEFAULT_RATE_LIMIT = 100


def rate_limit(count=100, period=60):
    """
    Rate limiting decorator for endpoints.

    :param count: Maximum number of requests allowed, or a callable that returns
        it. A callable is called on every request, so a changed setting applies
        right away; if it returns anything but a positive int, a warning is
        logged and DEFAULT_RATE_LIMIT is used.
    :param period: Time period in seconds

    Usage:
        @rate_limit(count=100, period=60)
        @rate_limit(count=100, period="minute")
        def my_endpoint():
            ...

    Returns 429 (Too Many Requests) when limit is exceeded.
    """
    def decorator(func):
        if (not callable(count) and type(count) != int) or type(period) != int:
            raise TypeError("Count and period must be integer")
        if not callable(count) and count < 1:
            raise ValueError(f"Invalid count: {count}. Must be larger than 0.")
        if period not in (1, 60, 3600, 86400):
            raise ValueError(f"Invalid period: {period}. Use 1, 60, 3600 or 86400.")

        # Storage for rate limit tracking: {ip: [(timestamp1, timestamp2, ...)]}
        # Using a dict with lists of timestamps for each IP
        request_history = {}

        def current_count():
            if not callable(count):
                return count
            value = count()
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                flask.current_app.logger.warning(
                    f"Invalid rate limit {value!r}, using {DEFAULT_RATE_LIMIT}"
                )
                return DEFAULT_RATE_LIMIT
            return value

        @wraps(func)
        def wrapper(*args, **kwargs):
            limit = current_count()
            client_ip = get_client_ip()

            current_time = time.time()
            cutoff_time = current_time - period

            # Initialize or get request history for this IP
            if client_ip not in request_history:
                request_history[client_ip] = []

            # Remove old requests outside the time window
            request_history[client_ip] = [
                timestamp for timestamp in request_history[client_ip]
                if timestamp > cutoff_time
            ]

            # Check if rate limit is exceeded
            if len(request_history[client_ip]) >= limit:
                # Calculate when the limit will reset
                oldest_request = min(request_history[client_ip])
                retry_after = max(0, math.ceil(oldest_request + period - current_time))

                # Log rate limit violation
                log = flask.current_app.logger
                log.warning(
                    f"Rate limit exceeded for IP {client_ip}: "
                    f"{len(request_history[client_ip])} requests in {period} "
                    f"(limit: {limit}/{period})"
                )

                # Return 429 Too Many Requests with Retry-After header
                response = flask.json.jsonify({
                    "error": "Rate limit exceeded",
                    "message": f"Too many requests. Limit: {limit} per {period}",
                    "retry_after": retry_after
                })
                response.status_code = 429
                response.headers["Retry-After"] = str(retry_after)
                response.headers["X-RateLimit-Limit"] = str(limit)
                response.headers["X-RateLimit-Remaining"] = "0"
                response.headers["X-RateLimit-Reset"] = str(int(oldest_request + period))
                return response

            # Add current request to history
            request_history[client_ip].append(current_time)

            # Add rate limit headers to response
            remaining = limit - len(request_history[client_ip])
            response = func(*args, **kwargs)

            # If response is a tuple (body, status_code), convert to Response object
            if isinstance(response, tuple):
                response = flask.make_response(response)

            # Add rate limit info headers
            if hasattr(response, 'headers'):
                response.headers["X-RateLimit-Limit"] = str(limit)
                response.headers["X-RateLimit-Remaining"] = str(remaining)
                if request_history[client_ip]:
                    oldest = min(request_history[client_ip])
                    response.headers["X-RateLimit-Reset"] = str(int(oldest + period))

            return response

        return wrapper

    return decorator

# Decorator alias equal to csrf.exempt for convenient import
csrf_exempt = csrf.exempt
