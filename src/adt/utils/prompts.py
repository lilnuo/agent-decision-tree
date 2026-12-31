"""Zero-dependency loader for specialist agent SOP prompts under prompts/<node_id>.md."""

from __future__ import annotations

from pathlib import Path


def _default_prompts_dirs() -> list[Path]:
    # 1. CWD prompts/  2. CWD .adt/prompts/  3. Repo root prompts/  4. Bundled package defaults/prompts/
    pkg_dir = Path(__file__).resolve().parents[1]
    repo_root = Path(__file__).resolve().parents[3]
    dirs = [
        Path.cwd() / "prompts",
        Path.cwd() / ".adt" / "prompts",
        repo_root / "prompts",
        pkg_dir / "defaults" / "prompts",
    ]
    seen: set[Path] = set()
    unique: list[Path] = []
    for d in dirs:
        res = d.resolve()
        if res not in seen:
            seen.add(res)
            unique.append(res)
    return unique


def load_node_prompt(
    node_id: str,
    agent_name: str | None = None,
    prompts_dir: str | Path | None = None,
) -> tuple[str | None, str | None]:
    """
    Loads Markdown SOP for a specialist node (trying `<node_id>.md`, then `<agent_name>.md`).
    Returns (prompt_text, prompt_path_str) or (None, None) when no prompt file exists.
    """
    candidates_names = [node_id]
    if agent_name and agent_name != node_id:
        candidates_names.append(agent_name)

    search_dirs: list[Path] = []
    if prompts_dir is not None:
        search_dirs.append(Path(prompts_dir).resolve())
    search_dirs.extend(_default_prompts_dirs())

    for base in search_dirs:
        if not base.is_dir():
            continue
        for name in candidates_names:
            path = base / f"{name}.md"
            if path.is_file():
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    return text, str(path)
    return None, None
