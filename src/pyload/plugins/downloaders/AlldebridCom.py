import json
import re
import time

from pyload.core.network.http.exceptions import BadHeader
from pyload.core.utils.web import parse as web_parse

from ..base.multi_downloader import MultiDownloader


class AlldebridCom(MultiDownloader):
    __name__ = "AlldebridCom"
    __type__ = "downloader"
    __version__ = "0.70"
    __status__ = "testing"

    __pattern__ = r"https?://(?:[\w-]+\.)?(?:alldebrid\.com|debrid\.it|alld\.io)/(?:(?:dl|f)/[\w\-^_]+|(?P<query>dl\?file=[^&#\s]+))"
    __config__ = [
        ("enabled", "bool", "Activated", True),
        ("use_premium", "bool", "Use premium account if available", True),
        ("fallback", "bool", "Fallback to free download if premium fails", False),
        ("chk_filesize", "bool", "Check file size", True),
        ("max_wait", "int", "Reconnect if waiting time is greater than minutes", 10),
        ("revert_failed", "bool", "Revert to standard download if fails", True),
        (
            "stream_quality",
            "Lowest;LD 144p;LD 240p;SD 380p;HQ 480p;HD 720p;HD 1080p;Highest",
            "Quality to download from stream hosters",
            "Highest",
        ),
    ]

    __description__ = """Alldebrid.com multi-downloader plugin"""
    __license__ = "GPLv3"
    __authors__ = [
        ("Andy Voigt", "spamsales@online.de"),
        ("GammaC0de", "nitzo2001[AT]yahoo[DOT]com"),
    ]

    DISPOSITION = False
    URL_REPLACEMENTS = [
        (
            r"https?://(?:www\.)?mega(?:\.co)?\.nz/#N!(?P<ID>[\w^_]+)!(?P<KEY>[\w\-,=]+)###n=(?P<OWNER>[\w^_]+)",
            lambda m: "https://mega.nz/#!{}!{}~~{}".format(
                m.group("ID"), m.group("KEY"), m.group("OWNER")
            ),
        ),
        (
            r"https?://(?:www\.)?mega(?:\.co)?\.nz/.*",
            lambda m: m.group(0).replace("_", "/"),
        ),
    ]

    # See https://docs.alldebrid.com/
    API_URL = "https://api.alldebrid.com/v4.1/"

    def api_request(self, method, get=None, post=None, multipart=False):
        get = get or {}
        get.update({
            "agent": "pyLoad",
            "version": self.pyload.version
        })
        json_data = json.loads(
            self.load(self.API_URL + method, get=get, post=post, multipart=multipart)
        )
        if json_data["status"] == "success":
            return json_data["data"]
        else:
            return json_data

    def sleep(self, sec):
        for _i in range(sec):
            if self.pyfile.abort:
                break
            time.sleep(1)

    def setup(self):
        self.chunk_limit = 16

    def grab_info(self):
        match = re.match(self.__pattern__, self.pyfile.url)
        self.query_link = bool(match and match["query"])
        self.DISPOSITION = False
        if not self.query_link:
            return super().grab_info()

        # Both duplicate checks need a filename before the transfer starts.
        try:
            headers = self.load(self.pyfile.url, just_header=True, referrer=False)
        except BadHeader as exc:
            if exc.code not in (405, 501):
                raise
            headers = {}

        disposition = headers.get("content-disposition", "")
        try:
            filename = web_parse.disposition(disposition) if disposition else None
        except ValueError:
            filename = None

        if not filename or filename == "dl":
            if "text/html" in headers.get("content-type", "").lower():
                self.fail(self._("AllDebrid returned HTML instead of a file"))
            # Some servers only send Content-Disposition on GET.
            filename = f"alldebrid-{self.pyfile.id}"
            self.DISPOSITION = True

        self.pyfile.name = filename
        self.log_info(self._("Link name: {}").format(filename))

    def handle_direct(self, pyfile):
        if not self.query_link:
            return super().handle_direct(pyfile)
        # The inherited method would replace the resolved filename with "dl".
        self.link = pyfile.url

    def handle_premium(self, pyfile):
        api_data = self.api_request(
            "link/unlock",
            post={
                "link": pyfile.url,
                "password": self.get_password(),
                "apikey": self.account.get_login("password"),
            },
        )

        if api_data.get("error", False):
            if api_data["error"]["code"] == "LINK_DOWN":
                self.offline()

            else:
                self.log_error(api_data["error"]["message"])
                self.temp_offline()

        else:
            if api_data["link"] == "" and "streams" in api_data:
                unlock_id = api_data["id"]
                streams = dict(
                    [
                        (
                            _s["quality"],
                            {
                                "ext": _s["ext"],
                                "filesize": _s["filesize"],
                                "id": _s["id"],
                            },
                        )
                        for _s in api_data["streams"]
                        if type(_s["quality"]) == int
                    ]
                )
                qualities = sorted(streams.keys())
                self.log_debug("AVAILABLE STREAMS: {}".format(qualities))
                desired_quality = self.config.get("stream_quality")
                if desired_quality == "Lowest":
                    chosen_quality = qualities[0]
                elif desired_quality == "Highest":
                    chosen_quality = qualities[-1]
                else:
                    desired_quality = int(re.search(r"\d+", desired_quality).group(0))
                    chosen_quality = min(qualities, key=lambda x: abs(x - desired_quality))
                self.log_debug("CHOSEN STREAM: {}".format(chosen_quality))

                stream_id = streams[chosen_quality]["id"]
                stream_name = (
                    api_data["filename"] + "." + streams[chosen_quality]["ext"]
                )
                stream_size = streams[chosen_quality]["filesize"]
                api_data = self.api_request(
                    "link/streaming",
                    post={
                                        "apikey": self.account.get_login("password"),
                        "id": unlock_id,
                        "stream": stream_id,
                    },
                )
                if api_data.get("error", False):
                    self.log_error(api_data["error"]["message"])
                    self.temp_offline()

                delayed_id = api_data.get("delayed")
                if delayed_id:
                    pyfile.set_custom_status("delayed stream")
                    while True:
                        api_data = self.api_request(
                            "link/delayed",
                            post={
                                "apikey": self.account.get_login("password"),
                                "id": delayed_id,
                            },
                        )
                        if "link" in api_data:
                            pyfile.name = stream_name
                            pyfile.size = stream_size
                            self.chunk_limit = api_data.get("max_chunks", 16)
                            self.link = api_data["link"]
                            return

                        self.sleep(5)

            pyfile.name = api_data["filename"]
            pyfile.size = api_data["filesize"]
            self.chunk_limit = api_data.get("max_chunks", 16)
            self.link = api_data["link"]
