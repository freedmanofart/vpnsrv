from __future__ import annotations

import json
import os
from pathlib import Path
from string import Template
from typing import Any


CONTENT_FILE = Path(
    os.getenv("BOT_CONTENT_FILE", str(Path(__file__).with_name("content.json")))
)


def _template_values() -> dict[str, str]:
    values = os.environ.copy()
    public_base = (
        values.get("PUBLIC_BASE_URL") or "https://freedomvpn.taile485ac.ts.net"
    ).rstrip("/")
    cabinet_url = values.get("WEB_CABINET_URL", "").strip()
    site_url = values.get("WEB_SITE_URL", "").strip()
    if not site_url and cabinet_url:
        site_url = cabinet_url.removesuffix("/cabinet").rstrip("/") + "/"
    values["WEB_CABINET_URL"] = cabinet_url or f"{public_base}/cabinet"
    values["WEB_SITE_URL"] = site_url or f"{public_base}/"
    return values


def _expand(value: Any, values: dict[str, str]) -> Any:
    if isinstance(value, str):
        return Template(value).safe_substitute(values)
    if isinstance(value, list):
        return [_expand(item, values) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item, values) for key, item in value.items()}
    return value


def load_content(path: Path = CONTENT_FILE) -> dict:
    with path.open(encoding="utf-8") as source:
        return _expand(json.load(source), _template_values())


CONTENT = load_content()


def text(name: str) -> str:
    return str(CONTENT.get("texts", {}).get(name, ""))


def link(name: str) -> str:
    return str(CONTENT.get("links", {}).get(name, "")).strip()


def platform(platform_id: str) -> dict | None:
    return next(
        (
            item
            for item in CONTENT.get("platforms", [])
            if item.get("id") == platform_id
        ),
        None,
    )
