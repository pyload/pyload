"""
Regression tests for the DdownloadCom account plugin:
- the interactive captcha iframe must point to a page that ddownload.com allows
  to be framed (HTML pages send X-Frame-Options / CSP frame-ancestors 'self')
- a still valid session is detected without asking for a captcha
- account info (premium, traffic, expiry) is read from the current account page
"""
import re
from unittest import mock

import pytest

from pyload.core.network.exceptions import Skip
from pyload.plugins.accounts import DdownloadCom as module
from pyload.plugins.accounts.DdownloadCom import DdownloadCom
from pyload.plugins.helpers import search_pattern

SITEKEY = "0x4AAAAAABm53D0OJNkESa1O"

LOGIN_PAGE = f"""
<html><head><title>Login - DDownload</title></head><body>
<form name="FL" action="/login.html" method="POST">
<input type="hidden" name="op" value="login">
<input type="hidden" name="redirect" value="https://ddownload.com">
<input type="text" name="login">
<input type="password" name="password">
<div class="cf-turnstile" data-sitekey="{SITEKEY}"></div>
</form></body></html>
"""

# A logged-in user is redirected from login.html to the start page.
# That page has neither a password field nor a logout link.
START_PAGE_LOGGED_IN = """
<html><head><title>Ultimate Cloud Storage - DDownload</title></head>
<body><a href="/account">My account</a></body></html>
"""

ACCOUNT_PAGE = """
<html><body>
<a class="st-top nosub out" href="/logout" title="Logout">Logout</a>
<span class="ma-ultimate-pill">Ultimate</span>
<div>Active until <b>10 January 2029</b></div>
<span id="trafficValue" hidden="">420</span>
<div class="ma-traffic" data-traffic="420000"></div>
</body></html>
"""

ACCOUNT_PAGE_OLD_LAYOUT = """
<html><body>
<a href="https://ddownload.com/?op=logout">Logout</a>
</body></html>
"""

ACCOUNT_PAGE_NO_PREMIUM_MARKERS = """
<html><body>
<a href="/logout">Logout</a>
<div>Registered account</div>
</body></html>
"""


def make_plugin(pages):
    """Create the plugin without a running core. `pages` maps a request to html."""
    plugin = object.__new__(DdownloadCom)
    plugin.pyload = mock.MagicMock()
    plugin.pyload.files = mock.MagicMock()
    plugin.data = ""
    plugin.requests = []

    def load(url, get=None, post=None, **kwargs):
        plugin.requests.append({"url": url, "get": get, "post": post})
        return pages(url, get, post)

    plugin.load = load
    plugin.skip_login = mock.MagicMock(side_effect=Skip("Already signed in"))
    plugin.check_errors = mock.MagicMock()
    for name in ("log_debug", "log_info", "log_warning", "log_error"):
        setattr(plugin, name, mock.MagicMock())
    plugin._ = lambda text: text
    return plugin


class TestCaptchaFrameUrl:
    """The captcha iframe must not point to a page that forbids framing."""

    def test_frame_url_is_not_a_html_page(self):
        url = DdownloadCom.CAPTCHA_FRAME_URL
        assert url.startswith(DdownloadCom.PLUGIN_URL + "/")
        assert url != DdownloadCom.PLUGIN_URL
        assert url != DdownloadCom.PLUGIN_URL + "/"
        assert not url.endswith((".html", ".php"))

    def test_signin_uses_frame_url_for_the_captcha_pyfile(self):
        def pages(url, get, post):
            return LOGIN_PAGE

        plugin = make_plugin(pages)
        captcha = mock.MagicMock()
        captcha.detect_key.return_value = SITEKEY
        captcha.challenge.return_value = "token"

        with mock.patch.object(module, "PyFile") as pyfile_cls, mock.patch.object(
            module, "Turnstile", return_value=captcha
        ):
            plugin.signin("user", "secret", {})

        pyfile_args = pyfile_cls.call_args[0]
        assert DdownloadCom.CAPTCHA_FRAME_URL in pyfile_args
        # the login page url must not be the frame url
        assert pyfile_args[2] != DdownloadCom.PLUGIN_URL


class TestSigninSessionDetection:
    def test_session_valid_on_login_page_old_layout(self):
        def pages(url, get, post):
            return ACCOUNT_PAGE_OLD_LAYOUT

        plugin = make_plugin(pages)
        with pytest.raises(Skip):
            plugin.signin("user", "secret", {})
        plugin.skip_login.assert_called_once()

    def test_session_valid_redirect_to_start_page(self):
        """Valid session: login.html redirects to a start page without logout link."""

        def pages(url, get, post):
            if get and get.get("op") == "my_account":
                return ACCOUNT_PAGE
            return START_PAGE_LOGGED_IN

        plugin = make_plugin(pages)
        with mock.patch.object(module, "Turnstile") as turnstile_cls:
            with pytest.raises(Skip):
                plugin.signin("user", "secret", {})

        plugin.skip_login.assert_called_once()
        # no captcha must be requested for a still valid session
        turnstile_cls.assert_not_called()
        # no login form was posted
        assert all(r["post"] is None for r in plugin.requests)

    def test_no_session_posts_login_form_with_captcha_token(self):
        def pages(url, get, post):
            if get and get.get("op") == "my_account":
                return LOGIN_PAGE  # logged out: redirected to the login page
            return LOGIN_PAGE

        plugin = make_plugin(pages)
        captcha = mock.MagicMock()
        captcha.detect_key.return_value = SITEKEY
        captcha.challenge.return_value = "turnstile-token"

        with mock.patch.object(module, "PyFile"), mock.patch.object(
            module, "Turnstile", return_value=captcha
        ):
            plugin.signin("user", "secret", {})

        plugin.skip_login.assert_not_called()
        posts = [r for r in plugin.requests if r["post"] is not None]
        assert len(posts) == 1
        form = posts[0]["post"]
        assert form["login"] == "user"
        assert form["password"] == "secret"
        assert form["cf-turnstile-response"] == "turnstile-token"
        assert form["op"] == "login"

    def test_start_page_without_logout_link_is_not_taken_as_login(self):
        """No password field and no proof of a session -> still ask for a login."""

        def pages(url, get, post):
            if get and get.get("op") == "my_account":
                return START_PAGE_LOGGED_IN  # no logout link: session not proven
            return START_PAGE_LOGGED_IN

        plugin = make_plugin(pages)
        captcha = mock.MagicMock()
        captcha.detect_key.return_value = None

        with mock.patch.object(module, "PyFile"), mock.patch.object(
            module, "Turnstile", return_value=captcha
        ):
            plugin.signin("user", "secret", {})

        plugin.skip_login.assert_not_called()
        assert any(r["post"] is not None for r in plugin.requests)


class TestLoginSkipPattern:
    @pytest.mark.parametrize(
        "html",
        [
            '<a href="/logout">Logout</a>',
            "<a href='/logout'>Logout</a>",
            '<a href="https://ddownload.com/?op=logout">Logout</a>',
        ],
    )
    def test_matches_logout_link(self, html):
        assert search_pattern(DdownloadCom.LOGIN_SKIP_PATTERN, html) is not None

    @pytest.mark.parametrize("html", [LOGIN_PAGE, START_PAGE_LOGGED_IN])
    def test_does_not_match_without_logout_link(self, html):
        assert search_pattern(DdownloadCom.LOGIN_SKIP_PATTERN, html) is None


class TestAccountInfoPatterns:
    def test_premium_pattern_matches_ultimate_badge(self):
        assert search_pattern(DdownloadCom.PREMIUM_PATTERN, ACCOUNT_PAGE) is not None

    def test_premium_pattern_does_not_match_plain_account(self):
        assert (
            search_pattern(
                DdownloadCom.PREMIUM_PATTERN, ACCOUNT_PAGE_NO_PREMIUM_MARKERS
            )
            is None
        )

    def test_valid_until_pattern_with_markup_around_the_date(self):
        m = search_pattern(DdownloadCom.VALID_UNTIL_PATTERN, ACCOUNT_PAGE)
        assert m is not None
        assert m.group(1) == "10 January 2029"

    def test_valid_until_pattern_plain_text(self):
        m = search_pattern(
            DdownloadCom.VALID_UNTIL_PATTERN, "<p>Active until 5 March 2030</p>"
        )
        assert m is not None
        assert m.group(1) == "5 March 2030"

    def test_traffic_pattern_reads_data_attribute_in_mb(self):
        m = search_pattern(DdownloadCom.TRAFFIC_LEFT_PATTERN, ACCOUNT_PAGE)
        assert m is not None
        assert m.groupdict()["S"] == "420000"
        assert DdownloadCom.TRAFFIC_LEFT_UNIT == "MB"

    def test_parse_traffic_matches_dashboard_value(self):
        plugin = make_plugin(lambda *a: "")
        # dashboard shows 420 GB for data-traffic="420000"
        assert plugin.parse_traffic("420000", "MB") == 420 * 1024**3

    def test_grab_info_with_current_account_page(self):
        def pages(url, get, post):
            return ACCOUNT_PAGE

        plugin = make_plugin(pages)
        info = plugin.grab_info("user", "secret", {})

        assert info["premium"] is True
        assert info["trafficleft"] == 420 * 1024**3
        assert plugin.requests[0]["get"] == {"op": "my_account"}
        # validuntil depends on an en_US locale being installed; the date itself
        # is covered by the pattern tests above
        assert info["validuntil"] is None or info["validuntil"] > 0

    def test_grab_info_without_premium_markers(self):
        def pages(url, get, post):
            return ACCOUNT_PAGE_NO_PREMIUM_MARKERS

        plugin = make_plugin(pages)
        info = plugin.grab_info("user", "secret", {})

        assert info["premium"] is False
