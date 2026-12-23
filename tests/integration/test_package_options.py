"""
The folder and the extraction options of a package, through the HTTP API and with real
archives.
"""
import os
import time
import zipfile

import pytest

from pyload.plugins.addons.ExtractArchive import ExtractArchive
from pyload.plugins.extractors.UnZip import UnZip

API_KEY_HEADER = "X-API-Key"


@pytest.fixture
def call(resilient_client, api_key):
    def _call(function, **body):
        return resilient_client.post(
            f"/api/{function}", json=body, headers={API_KEY_HEADER: api_key}
        )

    return _call


@pytest.fixture
def read(resilient_client, api_key):
    def _read(function, **params):
        return resilient_client.get(
            f"/api/{function}", query_string=params, headers={API_KEY_HEADER: api_key}
        ).json

    return _read


@pytest.fixture
def add(call):
    """Add packages to the collector, where nothing is downloaded."""
    added = []

    def _add(name="Release", **options):
        response = call(
            "add_package", name=name, links=["https://localhost/movie.zip"], dest=0, **options
        )
        assert response.status_code == 200
        added.append(response.json)
        return response.json

    yield _add
    call("delete_packages", package_ids=added)


class TestFolder:
    @pytest.mark.parametrize(
        "folder, expected",
        [
            (None, ["Release"]),
            ("", ["Release"]),
            ("..", ["Release"]),
            ("/", ["Release"]),
            ("App", ["App"]),
            ("App/Release 1", ["App", "Release_1"]),
            ("App\\Release", ["App", "Release"]),
            ("/etc/passwd", ["etc", "passwd"]),
            ("../../App/../Release/", ["App", "Release"]),
            ("C:\\App", ["C", "App"]),
        ],
    )
    def test_folder_of_a_new_package(self, add, read, folder, expected):
        pid = add(folder=folder)

        package = read("get_package_data", package_id=pid)
        assert package["folder"] == os.path.join(*expected)

    def test_slash_in_the_name_makes_no_subfolder(self, add, read):
        pid = add(name="App/Release")

        assert read("get_package_data", package_id=pid)["folder"] == "App_Release"

    def test_folder_can_be_changed(self, add, call, read):
        pid = add()

        call("set_package_data", package_id=pid, data={"_folder": "../App/Other"})

        package = read("get_package_data", package_id=pid)
        assert package["folder"] == os.path.join("App", "Other")


class TestExtractionOptions:
    def test_default_follows_the_settings(self, add, read):
        pid = add()

        package = read("get_package_data", package_id=pid)
        assert (package["extract"], package["delete_archives"]) == (None, None)

    def test_options_are_stored_and_listed(self, add, call, read, pyload_core):
        pid = add(extract=True, delete_archives=False)
        call("move_package", package_id=pid, destination=0)
        pyload_core.files.release_package(pid)

        packages = [
            read("get_package_data", package_id=pid),
            read("get_package_info", package_id=pid),
            *(x for x in read("getCollector") if x["pid"] == pid),
            *(x for x in read("getCollectorData") if x["pid"] == pid),
        ]
        assert [(x["extract"], x["delete_archives"]) for x in packages] == [(True, False)] * 4

        call("set_package_data", package_id=pid, data={"extract": None})
        assert read("get_package_data", package_id=pid)["extract"] is None

    def test_text_is_rejected(self, add, call, read):
        response = call("add_package", name="x", links=[], dest=0, extract="false")
        assert response.status_code == 500

        pid = add()
        response = call("set_package_data", package_id=pid, data={"delete_archives": "no"})
        assert response.status_code == 500
        assert read("get_package_data", package_id=pid)["delete_archives"] is None


class TestExtraction:
    @pytest.fixture
    def extract(self, add, pyload_core, tmp_path):
        """Finish a package with an archive and return what is in its folder after that."""
        storage = pyload_core.config.get("general", "storage_folder")
        pyload_core.config.set("general", "storage_folder", str(tmp_path / "downloads"))
        addon = ExtractArchive(pyload_core, pyload_core.addon_manager)
        addon.extractors = [UnZip]
        names = ("passwordfile", "deltotrash", "extract_default", "delete")
        settings = {name: addon.config.get(name) for name in names}
        addon.config.set("passwordfile", str(tmp_path / "passwords.txt"))
        addon.config.set("deltotrash", False)

        def _extract(default, delete, **options):
            addon.config.set("extract_default", default)
            addon.config.set("delete", delete)
            package = pyload_core.files.get_package(add(folder="App/Release", **options))
            folder = tmp_path / "downloads" / package.folder
            folder.mkdir(parents=True)
            with zipfile.ZipFile(folder / "movie.zip", "w") as archive:
                archive.writestr("movie.mkv", "data")

            addon.package_finished(package)
            deadline = time.monotonic() + 10
            while addon.extracting or len(addon.queue):
                assert time.monotonic() < deadline
                time.sleep(0.01)
            return sorted(os.listdir(folder))

        yield _extract
        for name, value in settings.items():
            addon.config.set(name, value)
        pyload_core.addon_manager.remove_event("package_deleted", addon.package_deleted)
        pyload_core.config.set("general", "storage_folder", storage)

    @pytest.mark.parametrize(
        "default, extract_option, extracted",
        [
            (True, None, True),
            (True, False, False),
            (False, None, False),
            (False, True, True),
        ],
    )
    def test_package_decides_before_the_setting(
        self, extract, default, extract_option, extracted
    ):
        files = extract(default, False, extract=extract_option)

        assert files == (["movie.mkv", "movie.zip"] if extracted else ["movie.zip"])

    @pytest.mark.parametrize(
        "setting, delete_archives, deleted",
        [
            (True, None, True),
            (True, False, False),
            (False, None, False),
            (False, True, True),
        ],
    )
    def test_archives_are_deleted_as_the_package_wants(
        self, extract, setting, delete_archives, deleted
    ):
        files = extract(True, setting, delete_archives=delete_archives)

        assert files == (["movie.mkv"] if deleted else ["movie.mkv", "movie.zip"])
