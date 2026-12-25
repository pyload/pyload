import re
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote

import flask

from pyload.core.api import Role
from pyload.webui.app import App
from pyload.webui.app.extensions import babel, csrf


def make_client(tmp_path):
    storage = tmp_path / "storage"
    storage.mkdir()
    api = Mock()
    config = {
        ("general", "storage_folder"): str(storage),
        ("webui", "theme"): "modern",
        ("webui", "use_ssl"): False,
        ("webui", "allow_iframe"): False,
    }
    api.get_config_value.side_effect = lambda section, key: config.get((section, key))
    api.get_cachedir.return_value = str(tmp_path / "cache")
    api.status_server.return_value = SimpleNamespace(
        download=False, proxy=False, reconnect=False, speed=0, active=0, queue=0, total=0
    )
    api.is_captcha_waiting.return_value = False
    api.get_info_by_plugin.return_value = {"pyload": "False", "plugins": "False"}

    app = flask.Flask("pyload.webui.app")
    app.config.update(SECRET_KEY="test", TESTING=True, PYLOAD_API=api)
    babel.init_app(app)
    csrf.init_app(app)
    App._configure_themes(app)
    App._configure_templating(app)
    App._configure_blueprints(app, "")

    client = app.test_client()
    with client.session_transaction() as session:
        session["authenticated"] = True
        session["role"] = Role.ADMIN
    return client, storage


def test_files_lists_and_serves_nested_files(tmp_path):
    client, storage = make_client(tmp_path)
    files = {
        "loose.txt": b"loose",
        "pkg/readme.txt": b"readme",
        "pkg/linux/Fedora 41.iso": b"fedora",
        "pkg/linux/x86_64/深层.bin": b"deep",
    }
    for rel, content in files.items():
        path = storage / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    response = client.get("/files")
    assert response.status_code == 200
    links = set(re.findall(r"href='(files/get/[^']+)'", response.get_data(as_text=True)))
    assert links == {f"files/get/{rel}" for rel in files}

    for link in links:
        download = client.get("/" + quote(link, safe="/"))
        assert download.status_code == 200
        assert download.data == files[link.removeprefix("files/get/")]
