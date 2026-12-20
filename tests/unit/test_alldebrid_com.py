import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pyload.core.network.exceptions import Fail
from pyload.core.network.http.exceptions import BadHeader
from pyload.plugins.downloaders.AlldebridCom import AlldebridCom


@pytest.mark.parametrize(
    "url",
    [
        "https://cdn.debrid.it/dl?file=abc123",
        "https://cdn.debrid.it/dl/-abc123/example.zip",
        "https://alldebrid.com/f/abc123",
        "https://alld.io/dl/abc123",
    ],
)
def test_direct_link_pattern(url):
    assert re.match(AlldebridCom.__pattern__, url)


def test_missing_file_id():
    assert not re.match(AlldebridCom.__pattern__, "https://cdn.debrid.it/dl?file=")


@pytest.fixture
def downloader():
    plugin = object.__new__(AlldebridCom)
    plugin.pyfile = SimpleNamespace(
        id=42, url="https://cdn.debrid.it/dl?file=abc123", name="dl"
    )
    plugin._ = lambda text: text
    plugin.info = {}
    plugin.log_info = Mock()
    plugin.load = Mock()
    return plugin


def test_filename_available_before_duplicate_check(downloader):
    downloader.load.return_value = {
        "content-disposition": "attachment; filename*=UTF-8''my%20file.zip"
    }
    downloader.grab_info()
    assert downloader.pyfile.name == "my file.zip"
    downloader.handle_direct(downloader.pyfile)
    assert downloader.pyfile.name == "my file.zip"
    assert downloader.link == downloader.pyfile.url
    downloader.load.assert_called_once_with(
        downloader.pyfile.url, just_header=True, referrer=False
    )


def test_legacy_link_preserves_path_filename(downloader):
    downloader.pyfile.url = "https://cdn.debrid.it/dl/-abc123/example.zip"
    downloader.isresource = Mock(return_value=downloader.pyfile.url)
    downloader.grab_info()
    downloader.handle_direct(downloader.pyfile)
    assert downloader.pyfile.name == "example.zip"
    downloader.load.assert_not_called()


@pytest.mark.parametrize("response", [{}, BadHeader(405, {}), BadHeader(501, {})])
def test_fallback_to_download_headers(downloader, response):
    downloader.load.side_effect = [response]
    downloader.grab_info()
    assert downloader.pyfile.name == "alldebrid-42"
    assert downloader.DISPOSITION is True


def test_missing_file_propagates_http_error(downloader):
    downloader.load.side_effect = BadHeader(404, {})
    with pytest.raises(BadHeader):
        downloader.grab_info()


def test_reject_html_error_page(downloader):
    downloader.load.return_value = {"content-type": "text/html; charset=UTF-8"}
    with pytest.raises(Fail):
        downloader.grab_info()
