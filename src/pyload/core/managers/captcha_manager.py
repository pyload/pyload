import time
from threading import Lock

from ..utils.struct.lock import lock


class CaptchaManager:
    def __init__(self, core):
        self.lock = Lock()
        self.pyload = core
        self._ = core._
        self.tasks = []  #: Task store, for outgoing tasks only

        self.ids = 0  #: Only for internal purpose

    @lock
    def new_task(self, captcha_format, params, result_type):
        task = CaptchaTask(self.ids, captcha_format, params, result_type)
        self.ids += 1
        return task

    @lock
    def remove_task(self, task):
        if task in self.tasks:
            self.tasks.remove(task)

    @lock
    def get_task(self):
        # Account logins can block account updates until the challenge expires.
        # Keep FIFO order within each group and leave task IDs unchanged.
        first_download = None
        for task in self.tasks:
            if task.status not in ("waiting", "shared-user") or not task.is_waiting():
                continue
            if task.captcha_params.get("plugin_type") == "account":
                return task
            if first_download is None:
                first_download = task
        return first_download

    @lock
    def get_task_by_id(self, tid):
        for task in self.tasks:
            if task.id == str(tid):  #: Task ids are strings
                return task
        return None

    def handle_captcha(self, task, timeout):
        cli = self.pyload.is_client_connected()

        task.set_waiting(timeout)

        # if cli:  #: Client connected -> should solve the captcha
        #     task.set_waiting(50)  #: Wait minimum 50 sec for response

        for plugin in self.pyload.addon_manager.active_plugins():
            try:
                plugin.captcha_task(task)
            except Exception:
                self.pyload.log.warning(
                    self.pyload._("Unable to create captcha task"),
                    exc_info=self.pyload.debug > 1,
                    stack_info=self.pyload.debug > 2
                )

        if task.handler or cli:  #: The captcha was handled
            self.tasks.append(task)
            return True

        task.error = self._("No Client connected for captcha decrypting")

        return False


class CaptchaTask:
    def __init__(self, id, captcha_format, captcha_params=None, result_type="textual"):
        self.id = str(id)
        self.captcha_params = captcha_params or {}
        self.captcha_format = captcha_format
        self.captcha_result_type = result_type
        self.handler = []  #: the addon plugins that will take care of the solution
        self.result = None
        self.wait_until = 0
        self.error = None  #: error message

        self.status = "init"
        self.data = {}  #: handler can store data here

    def get_captcha(self):
        return self.captcha_params, self.captcha_format, self.captcha_result_type

    def set_result(self, result):
        if self.is_textual() or self.is_interactive() or self.is_invisible():
            self.result = result

        elif self.is_positional():
            try:
                parts = result.split(",")
                self.result = (int(parts[0]), int(parts[1]))
            except Exception:
                self.result = None

    def get_result(self):
        return self.result

    def get_status(self):
        return self.status

    def set_waiting(self, sec):
        """
        let the captcha wait secs for the solution.
        """
        self.wait_until = max(time.monotonic() + sec, self.wait_until)
        self.status = "waiting"

    def is_waiting(self):
        if self.result or self.error or time.monotonic() > self.wait_until:
            return False

        return True

    def is_textual(self):
        """
        returns if text is written on the captcha.
        """
        return self.captcha_result_type == "textual"

    def is_positional(self):
        """
        returns if user have to click a specific region on the captcha.
        """
        return self.captcha_result_type == "positional"

    def is_interactive(self):
        """
        returns if user has to solve the captcha in an interactive iframe.
        """
        return self.captcha_result_type == "interactive"

    def is_invisible(self):
        """
        returns if invisible (browser only, no user interaction) captcha.
        """
        return self.captcha_result_type == "invisible"

    def set_waiting_for_user(self, exclusive):
        if exclusive:
            self.status = "user"
        else:
            self.status = "shared-user"

    def timed_out(self):
        return time.monotonic() > self.wait_until

    def invalid(self):
        """
        indicates the captcha was not correct.
        """
        [x.captcha_invalid(self) for x in self.handler]

    def correct(self):
        [x.captcha_correct(self) for x in self.handler]

    def __str__(self):
        return f"<CaptchaTask '{self.id}'>"
