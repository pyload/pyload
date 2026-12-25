from unittest.mock import MagicMock

from pyload.core.managers.captcha_manager import CaptchaManager


def test_login_captchas_take_priority_without_reordering_downloads():
    manager = CaptchaManager(MagicMock())

    def add(params):
        task = manager.new_task("interactive", params, "interactive")
        manager.handle_captcha(task, 300)
        return task

    download = add({"plugin_type": "downloader"})
    download.set_waiting_for_user(exclusive=False)
    legacy = add({})
    expired = add({"plugin_type": "account"})
    expired.wait_until = 0
    exclusive = add({"plugin_type": "account"})
    exclusive.set_waiting_for_user(exclusive=True)
    first = add({"plugin_type": "account"})
    second = add({"plugin_type": "account"})

    for expected in [first, second, download, legacy]:
        assert manager.get_task() is expected
        assert manager.get_task_by_id(expected.id) is expected
        manager.remove_task(expected)
    assert manager.get_task() is None
