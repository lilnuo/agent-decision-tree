"""Resource path resolution and workspace initialization helpers for `adt`."""

from __future__ import annotations

import os
import re
import shutil
import ssl
from pathlib import Path
from typing import Any

_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SYSTEM_CA_CANDIDATES = (
    "/etc/ssl/cert.pem",
    "/etc/ssl/certs/ca-certificates.crt",
)


def build_ssl_context() -> ssl.SSLContext:
    """
    Build a strictly verified SSLContext (`CERT_REQUIRED`).
    On macOS Python 3.12 framework builds where OpenSSL's default cafile is unset,
    falls back to standard OS CA bundles or `certifi` without ever disabling verification.
    """
    paths = ssl.get_default_verify_paths()
    if paths.cafile or paths.capath:
        return ssl.create_default_context()
    for cand in _SYSTEM_CA_CANDIDATES:
        if Path(cand).is_file():
            return ssl.create_default_context(cafile=cand)
    try:
        import certifi  # type: ignore[import-not-found]

        return ssl.create_default_context(cafile=certifi.where())
    except (ImportError, OSError):
        return ssl.create_default_context()


def load_dotenv_if_present(search_dirs: list[Path] | None = None) -> list[str]:
    """
    Zero-dependency `.env` loader. Checks `<dir>/.env` in `search_dirs`
    (default: `[cwd, cwd/.adt]`), sets missing environment variables via
    `os.environ.setdefault` (never overwrites existing values), and returns
    only the list of loaded key names (never secret values).
    """
    dirs = search_dirs if search_dirs is not None else [Path.cwd(), Path.cwd() / ".adt"]
    loaded: list[str] = []
    for d in dirs:
        env_file = Path(d) / ".env"
        if not env_file.is_file():
            continue
        text = env_file.read_text(encoding="utf-8", errors="ignore")
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            if not _ENV_KEY_RE.match(key):
                continue
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key not in os.environ:
                os.environ[key] = val
                loaded.append(key)
    return loaded


def _package_defaults_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "defaults"


def _repo_root_dir() -> Path:
    return Path(__file__).resolve().parents[3]


def resolve_default_tree(tree_arg: str | Path | None = None) -> Path:
    """
    Resolve the behavior tree YAML path robustly whether run from the source repo
    or from any external repository after `pip install` / `pipx install`.
    """
    if tree_arg is not None:
        explicit = Path(tree_arg)
        if explicit.is_file():
            return explicit
        # Only fall back when the user kept the CLI default value ("config/tree.yaml")
        if str(tree_arg) != "config/tree.yaml":
            return explicit

    candidates = [
        Path.cwd() / "config" / "tree.yaml",
        Path.cwd() / ".adt" / "tree.yaml",
        _repo_root_dir() / "config" / "tree.yaml",
        _package_defaults_dir() / "tree.yaml",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand

    # Return explicit or default path so callers get a clear FileNotFoundError
    return Path(tree_arg) if tree_arg is not None else Path("config/tree.yaml")


def init_workspace(target_dir: str | Path = ".", force: bool = False) -> dict[str, Any]:
    """
    Initialize `.adt/` config templates in `target_dir` and return ready-to-use
    MCP client configuration for Cursor / Claude Code / Antigravity.
    """
    root = Path(target_dir).resolve()
    adt_dir = root / ".adt"
    adt_dir.mkdir(parents=True, exist_ok=True)

    defaults_dir = _package_defaults_dir()
    repo_config_dir = _repo_root_dir() / "config"

    created: list[str] = []
    skipped: list[str] = []

    # 1. providers.yaml.example
    providers_dst = adt_dir / "providers.yaml.example"
    providers_src = defaults_dir / "providers.yaml.example"
    if not providers_src.is_file():
        providers_src = repo_config_dir / "providers.yaml"
    if providers_dst.exists() and not force:
        skipped.append(str(providers_dst))
    elif providers_src.is_file():
        shutil.copyfile(providers_src, providers_dst)
        created.append(str(providers_dst))

    # 2. .env.example
    env_dst = adt_dir / ".env.example"
    env_content = (
        "# OpenAI-compatible API settings for `adt run --executor api`\n"
        "OPENAI_API_KEY=sk-your-key-here\n"
        "DEEPSEEK_API_KEY=sk-your-deepseek-key-here\n"
        "MOONSHOT_API_KEY=sk-your-moonshot-key-here\n"
        "# Optional single-endpoint fallback (when --providers is omitted)\n"
        "ADT_API_KEY=sk-your-key-here\n"
        "ADT_BASE_URL=https://api.openai.com/v1\n"
        "ADT_MODEL_FAST=gpt-4o-mini\n"
        "ADT_MODEL_BALANCED=gpt-4o\n"
        "ADT_MODEL_STRONG=gpt-4o\n"
    )
    if env_dst.exists() and not force:
        skipped.append(str(env_dst))
    else:
        env_dst.write_text(env_content, encoding="utf-8")
        created.append(str(env_dst))

    mcp_config = {
        "mcpServers": {
            "agent-decision-tree": {
                "command": "adt",
                "args": ["serve-mcp", "--default-repo", str(root)],
            }
        }
    }

    return {
        "workspace": str(root),
        "adt_dir": str(adt_dir),
        "created": created,
        "skipped": skipped,
        "mcp_config": mcp_config,
    }
