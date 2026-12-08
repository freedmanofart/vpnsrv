import re
from dataclasses import dataclass, field
from ipaddress import ip_address
from urllib.parse import parse_qs, urlencode, urlsplit

from app.core.config import settings


@dataclass(frozen=True)
class TelegramProxy:
    server: str
    port: int
    secret: str = field(repr=False)

    @classmethod
    def from_url(cls, url: str) -> "TelegramProxy | None":
        try:
            parsed = urlsplit(url.strip())
            if (parsed.scheme, parsed.netloc.lower()) != ("tg", "proxy"):
                return None
            if parsed.path or parsed.fragment:
                return None
            query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
            server, = query["server"]
            port, = query["port"]
            secret, = query["secret"]
        except (KeyError, ValueError):
            return None
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            return None
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,512}={0,2}", secret):
            return None
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", server):
            try:
                ip_address(server)
            except ValueError:
                return None
            if "%" in server:
                return None
        return cls(server=server, port=int(port), secret=secret)

    @property
    def url(self) -> str:
        return "tg://proxy?" + urlencode(
            {"server": self.server, "port": self.port, "secret": self.secret}
        )

    @property
    def web_url(self) -> str:
        return "https://t.me/" + self.url.removeprefix("tg://")


def configured_telegram_proxy() -> TelegramProxy | None:
    return TelegramProxy.from_url(settings.telegram_proxy_url.get_secret_value())
