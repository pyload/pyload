import json
import os
from unittest import mock

import pytest

from pyload.plugins.downloaders import MegaCoNz as mega_module
from pyload.plugins.downloaders.MegaCoNz import (
    MegaChunkedDownload,
    MegaCoNz,
    OverQuotaError,
)

CHUNK_SIZE = 1024 * 1024


class RetryCalled(Exception):
    pass


def make_plugin():
    plugin = mock.MagicMock()
    plugin.config.get.return_value = 1  # chunk size in MB
    plugin.CHUNK_METADATA_SUFFIX = ".chunks"
    plugin.chunk_limit = 1
    plugin.pyload.config.get.return_value = 1  # download chunks
    plugin.pyfile.abort = False
    # @threaded starts workers through the thread manager; run them inline
    plugin.pyload.adm.start_thread.side_effect = lambda func, *args, **kwargs: func(
        *args, **kwargs
    )
    return plugin


def make_browser(sizes):
    """A browser whose downloads write `sizes[n]` bytes for the n-th call."""
    calls = iter(sizes)
    browser = mock.MagicMock()

    def http_download(url, filename, resume=False, chunks=1):
        with open(filename, "wb") as fp:
            fp.write(b"x" * next(calls))

    browser.http_download.side_effect = http_download
    return browser


def test_empty_chunk_raises_over_quota_and_removes_file(tmp_path):
    filename = str(tmp_path / "file.bin")
    dl = MegaChunkedDownload(
        make_plugin(), "https://example.com/dl", filename, CHUNK_SIZE
    )
    browser = make_browser([0])

    with pytest.raises(OverQuotaError):
        dl.download_chunk(browser, dl.url, filename, 0, 0, CHUNK_SIZE - 1)

    assert not os.path.exists(f"{filename}.chunk0")


def test_run_does_not_record_empty_chunk(tmp_path):
    filename = str(tmp_path / "file.bin")
    dl = MegaChunkedDownload(
        make_plugin(), "https://example.com/dl", filename, 2 * CHUNK_SIZE
    )
    browser = make_browser([CHUNK_SIZE, 0])

    def fake_progress():
        dl.aggregated_dl = mock.MagicMock()
        dl.aggregated_dl.abort = False
        dl.aggregated_dl.register_browser.return_value = browser
        return dl.aggregated_dl

    with mock.patch.object(dl, "initialize_progress", side_effect=fake_progress):
        with pytest.raises(OverQuotaError):
            dl.run()

    with open(dl.get_chunk_metadata_path()) as fp:
        metadata = json.load(fp)
    assert metadata["chunks_downloaded"] == {"0": CHUNK_SIZE}


def test_process_retries_when_quota_wait_is_zero():
    plugin = object.__new__(MegaCoNz)
    plugin.info = {
        "pattern": {
            "NID": None,
            "ID1": "abc",
            "ID2": None,
            "ID3": None,
            "K1": "key",
            "K2": None,
            "K3": None,
        }
    }
    plugin.premium = False
    plugin.pyload = mock.MagicMock()
    plugin.pyfile = mock.MagicMock()
    plugin.log_debug = plugin.log_warning = plugin.log_info = mock.MagicMock()
    plugin._ = lambda text: text
    plugin.check_exists = mock.MagicMock()
    plugin.config = mock.MagicMock()
    plugin.config.get.return_value = False  # use_chunked off
    plugin.download = mock.MagicMock(side_effect=OverQuotaError())
    plugin.calc_overquota_wait = mock.MagicMock(return_value=0)
    plugin.decrypt_file = mock.MagicMock()
    plugin.retry = mock.MagicMock(side_effect=RetryCalled())

    client = mock.MagicMock()
    client.api_request.side_effect = [
        {"at": "attr", "s": 10, "g": "https://example.com/dl"},
        {},
    ]

    with mock.patch.object(
        mega_module, "MegaClient", return_value=client
    ), mock.patch.object(
        mega_module.MegaCrypto, "base64_to_a32", return_value=[0] * 8
    ), mock.patch.object(
        mega_module.MegaCrypto, "decrypt_attr", return_value={"n": "file.bin"}
    ):
        with pytest.raises(RetryCalled):
            plugin.process(plugin.pyfile)

    plugin.retry.assert_called_once()
    assert plugin.retry.call_args.kwargs["wait"] == 60
    plugin.decrypt_file.assert_not_called()
