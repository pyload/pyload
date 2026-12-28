import os
from unittest.mock import MagicMock

import pytest

from pyload.plugins.base.decrypter import BaseDecrypter


def create_packages(packages, pack_folder, folder_per_package=True):
    decrypter = BaseDecrypter.__new__(BaseDecrypter)
    decrypter.pyfile = MagicMock()
    package = decrypter.pyfile.package.return_value
    package.folder = pack_folder
    package.password = ""
    package.queue = 1
    package.extract = True
    package.delete_archives = False
    decrypter.pyload = MagicMock()
    decrypter.pyload.config.get.return_value = folder_per_package
    decrypter.config = MagicMock()
    decrypter.config.get.return_value = "Default"
    decrypter._ = lambda text: text
    decrypter.log_info = decrypter.log_debug = MagicMock()
    decrypter.fixurl = lambda url: url
    decrypter.packages = packages

    decrypter._create_packages()
    return decrypter.pyload.api


@pytest.mark.parametrize(
    "folder, pack_folder, folder_per_package, expected",
    [
        ("Season", "Release", True, "Season"),
        ("Season", os.path.join("Apps", "Release"), True, os.path.join("Apps", "Season")),
        ("a/../b", os.path.join("Apps", "Release"), True, os.path.join("Apps", "a..b")),
        ("Season", os.path.join("Apps", "Release"), False, os.path.join("Apps", "Release")),
        (os.path.join("Apps", "Release"), os.path.join("Apps", "Release"), True, os.path.join("Apps", "Release")),
    ],
)
def test_new_packages_stay_in_the_parent_folder(
    folder, pack_folder, folder_per_package, expected
):
    api = create_packages([("Name", ["url"], folder)], pack_folder, folder_per_package)

    api.set_package_data.assert_called_once_with(
        api.add_package.return_value, {"_folder": expected}
    )


def test_new_packages_keep_the_extraction_options():
    api = create_packages([("Name", ["url"], "Folder")], "Release")

    api.add_package.assert_called_once_with(
        "Name", ["url"], 1, extract=True, delete_archives=False
    )
