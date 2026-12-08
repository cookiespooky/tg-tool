"""Standalone paths and flat configuration for tg-tool."""

import json
import os
import re
import sys
from pathlib import Path

CONFIG_NAME = "tg-tool.yaml"
# A program that runs tg-tool under its own name (it passes the settings as TG_TOOL_CONFIG_JSON) says how messages
# should call the settings file and the two commands, so a hint names what its user really types.
SETTINGS = os.environ.get("TG_TOOL_SETTINGS_NAME") or CONFIG_NAME
BOT_CMD = os.environ.get("TG_TOOL_BOT_COMMAND") or "tg-tool bot"
ACCOUNT_CMD = os.environ.get("TG_TOOL_ACCOUNT_COMMAND") or "tg-tool account"


def _parse(text):
    out = {}
    for line in text.splitlines():
        line = re.sub(r"\s+#.*$", "", line).rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        match = re.match(r"^([A-Za-z_]\w*):\s*(.*)$", line)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if value.startswith("[") and value.endswith("]"):
            out[key] = [item.strip().strip("\"'") for item in value[1:-1].split(",") if item.strip()]
        else:
            out[key] = value.strip("\"'")
    return out


def _root():
    given = os.environ.get("TG_TOOL_ROOT")
    if given:
        return Path(os.path.expanduser(given)).resolve()
    for folder in (Path.cwd().resolve(), *Path.cwd().resolve().parents):
        if (folder / CONFIG_NAME).is_file():
            return folder
    if {"-h", "--help"} & set(sys.argv[1:]):             # help must work before anything is configured
        return Path.cwd().resolve()
    print(f"error: no {CONFIG_NAME} in this folder or above it\nhint: run from a configured folder or set TG_TOOL_ROOT", file=sys.stderr)
    raise SystemExit(2)


ROOT = _root()
CONFIG = Path(os.path.expanduser(os.environ.get("TG_TOOL_CONFIG", str(ROOT / CONFIG_NAME))))
if os.environ.get("TG_TOOL_CONFIG_JSON"):
    cfg = json.loads(os.environ["TG_TOOL_CONFIG_JSON"])
else:
    cfg = _parse(CONFIG.read_text(encoding="utf-8")) if CONFIG.is_file() else {}
CONF = Path(os.path.expanduser(os.environ.get("TG_TOOL_CONF", str(Path.home() / ".config" / "tg-tool"))))


def path(key, default=None):
    value = cfg.get(key, default)
    if value is None:
        print(f"error: {key} is not configured\nhint: add {key}: <path> to {SETTINGS}", file=sys.stderr)
        raise SystemExit(2)
    if isinstance(value, list):
        value = value[0]
    result = Path(os.path.expanduser(str(value)))
    return (result if result.is_absolute() else ROOT / result).resolve()


STATE = Path(os.path.expanduser(os.environ.get("TG_TOOL_STATE", str(path("state", ".tg-tool/state")))))
OWNER = str(cfg.get("owner") or "")


def env_file(name):
    override = os.environ.get("TG_TOOL_TELEGRAM_ENV") if name == "telegram.env" else None
    source = Path(os.path.expanduser(override)) if override else CONF / name
    out = {}
    for line in source.read_text(encoding="utf-8").splitlines() if source.is_file() else []:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip()
    include = out.pop("INCLUDE", None)
    if include:
        inherited = {}
        included = Path(os.path.expanduser(include))
        for line in included.read_text(encoding="utf-8").splitlines() if included.is_file() else []:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                inherited[key.strip()] = value.strip()
        out = {**inherited, **out}
    return out
