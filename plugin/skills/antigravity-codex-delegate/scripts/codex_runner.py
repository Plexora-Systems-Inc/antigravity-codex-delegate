#!/usr/bin/env python3
"""Run Codex with explicit sandbox flags, managed worktrees, and validated artifacts."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterator, Mapping, Sequence

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None


PROMPT_HEADER = (
    "Act as a principal engineer. The task specification is in <stdin>. "
    "Implement it, run relevant self-tests, and keep stdout concise. Do not commit or push."
)
REVIEW_HEADER = (
    "Act as a read-only code reviewer. Use the review scope in <stdin>. "
    "Report actionable findings with file and line references. Do not edit, commit, or push."
)
ADVERSARIAL_HEADER = (
    "Act as a read-only adversarial auditor. Use the review scope in <stdin>. "
    "Look for failure modes, broken assumptions, and security regressions. "
    "Report actionable findings and mitigations with file and line references. "
    "Do not edit, commit, or push."
)
DELIBERATE_HEADER = (
    "Act as a rigorous, read-only deliberation participant. Follow the debate packet in <stdin>. "
    "Ground claims in the supplied facts, explicitly separate facts, estimates, and value judgments, "
    "avoid fabricating unverified numbers, and do not edit, commit, or push."
)
CONFIG_KEYS = ("model", "model_reasoning_effort", "service_tier")
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra")
PRESETS = ("fast", "standard", "deep")
PRESET_DEFAULT_EFFORT = {"fast": "medium", "standard": "high", "deep": "high"}
EXEC_FLAGS = ("--approve-for-me", "--ignore-user-config", "--worktree", "--output-schema", "--json")
USAGE_KEYS = (
    "input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens"
)


def build_subprocess_env() -> dict[str, str]:
    """Extend PATH without changing the parent process environment."""
    env = os.environ.copy()
    home = Path.home()
    path = env.get("PATH", "")
    dirs = [entry for entry in (path.split(os.pathsep) if path else []) if entry and entry != "."]
    if os.name == "nt":
        dirs.extend((
            Path(env.get("APPDATA", home / "AppData/Roaming")) / "npm",
            Path(env.get("LOCALAPPDATA", home / "AppData/Local")) / "Programs",
            home / ".local/bin",
        ))
    else:
        dirs.extend((home / ".local/bin", "/opt/homebrew/bin", "/usr/local/bin", home / ".npm-global/bin"))
    dirs = [os.path.abspath(directory) for directory in dirs]
    env["PATH"] = os.pathsep.join(dict.fromkeys(dirs))
    return env


def resolve_codex_bin(exclude_dirs: Sequence[Path | str] = ()) -> str | None:
    """Resolve codex from explicit PATH/fallback directories without searching CWD."""
    excluded = {Path(d).resolve() for d in exclude_dirs if d}
    try:
        excluded.add(Path.cwd().resolve())
    except OSError:
        pass
    candidates = ("codex.exe", "codex.cmd") if os.name == "nt" else ("codex",)
    for directory in build_subprocess_env()["PATH"].split(os.pathsep):
        if not directory or not os.path.isabs(directory):
            continue
        dir_path = Path(directory)
        try:
            if dir_path.resolve() in excluded:
                continue
        except OSError:
            continue
        for name in candidates:
            candidate = dir_path / name
            try:
                if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
                    return str(candidate)
            except OSError:
                continue
    return None


def same_path(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return first.samefile(second)
    except OSError:
        return False


def state_path() -> Path:
    return Path.home() / ".codex" / "state_5.sqlite"


def checked_path(path: Path | str) -> Path:
    """Protect the Codex state database from accidental use as a runner file."""
    path = Path(path).expanduser().absolute()
    if same_path(path, state_path()):
        raise ValueError("the Codex state database cannot be used as a runner file")
    return path


def chmod_private(target: int | Path | str, mode: int = 0o600) -> None:
    """Apply POSIX permission bits to a path or file descriptor on POSIX."""
    if os.name != "nt":
        os.chmod(target, mode)


def write_private_bytes(path: Path | str, data: bytes) -> None:
    """Atomically write a file with 0600 permissions on POSIX."""
    path = checked_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        chmod_private(fd)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def write_private_text(path: Path | str, text: str) -> None:
    write_private_bytes(path, text.encode("utf-8"))


TOML_BASIC = r'"(?:[^"\\\r\n]|\\[^\r\n])*"'
TOML_LITERAL = r"'[^'\r\n]*'"
TOML_TOKENS = re.compile(
    r'''"""(?:\\[\s\S]|[^\\])*?"""{1,3}''' + "|"
    + r"'''[\s\S]*?'''{1,3}|" + TOML_BASIC + "|" + TOML_LITERAL
    + r"""|#[^\r\n]*|\r?\n|[\[\]{},]|[^#"'[\]{},\r\n]+|."""
)
TOML_KEY = rf"(?:[A-Za-z0-9_-]+|{TOML_BASIC}|{TOML_LITERAL})"
TOML_KEY_PATH = rf"{TOML_KEY}(?:[ \t]*\.[ \t]*{TOML_KEY})*"


def toml_statements(text: str, separator: str = "\n") -> Iterator[str]:
    """Split assignments while keeping strings and value containers intact."""
    parts = []
    closing = []
    for match in TOML_TOKENS.finditer(text):
        token = match[0]
        if token.startswith("#"):
            continue
        if token in ('"', "'", "\r"):
            raise ValueError("unterminated TOML string or invalid newline")
        if token == "[" or token == "{":
            closing.append("]" if token == "[" else "}")
        elif token == "]" or token == "}":
            if not closing or closing.pop() != token:
                raise ValueError("unbalanced TOML delimiters")
        if token.replace("\r\n", "\n") == separator and not closing:
            yield "".join(parts).strip()
            parts.clear()
        else:
            parts.append(token)
    if closing:
        raise ValueError("unbalanced TOML delimiters")
    yield "".join(parts).strip()


def toml_scalar_string(token: str) -> str:
    if not token.startswith(("'", '"')):
        return token
    if token.startswith("'"):
        return token[1:-1]
    token = re.sub(r'\\\\|\\U([0-9a-fA-F]{8})',
                   lambda part: json.dumps(chr(int(part[1], 16)))[1:-1] if part[1] else part[0],
                   token)
    return json.loads(token)


def legacy_config(text: str) -> dict[str, Any]:
    """Read the whitelisted TOML scalars on Python 3.10."""
    config = {}
    seen = set()
    section = ()
    proxy_key = ("features", "respect_system_proxy")
    for statement in toml_statements(text):
        if not statement:
            continue
        table = re.fullmatch(rf"\[[ \t]*({TOML_KEY_PATH})[ \t]*\]", statement)
        if table:
            section = tuple(map(toml_scalar_string, re.findall(TOML_KEY, table[1])))
            continue
        if re.fullmatch(rf"\[\[[ \t]*{TOML_KEY_PATH}[ \t]*\]\]", statement):
            section = (None,)
            continue
        entry = re.fullmatch(rf"({TOML_KEY_PATH})[ \t]*=[ \t]*(.+)", statement, re.DOTALL)
        if not entry:
            raise ValueError("invalid TOML assignment")
        key = section + tuple(map(toml_scalar_string, re.findall(TOML_KEY, entry[1])))
        value = entry[2].strip()
        entries = [(key, value)]
        if key == ("features",) and value.startswith("{") and value.endswith("}"):
            for item in toml_statements(value[1:-1], separator=","):
                feature = re.fullmatch(rf"({TOML_KEY})[ \t]*=[ \t]*(.+)", item, re.DOTALL)
                if feature and toml_scalar_string(feature[1]) == "respect_system_proxy":
                    entries.append((proxy_key, feature[2].strip()))
        for key, value in entries:
            if key != proxy_key and not (len(key) == 1 and key[0] in CONFIG_KEYS):
                continue
            if key in seen:
                raise ValueError("duplicate TOML setting")
            seen.add(key)
            if key == proxy_key:
                if value == "true":
                    config["features"] = {"respect_system_proxy": True}
            elif re.fullmatch(rf"{TOML_BASIC}|{TOML_LITERAL}", value):
                config[key[0]] = toml_scalar_string(value)
    return config


def read_config() -> dict[str, Any]:
    try:
        path = checked_path(Path.home() / ".codex" / "config.toml")
        if tomllib is None:
            return legacy_config(path.read_text(encoding="utf-8"))
        with path.open("rb") as config:
            return tomllib.load(config)
    except (OSError, ValueError):
        return {}


def load_cached_models() -> list[dict[str, Any]]:
    try:
        cache = checked_path(Path.home() / ".codex" / "models_cache.json")
        data = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    models = data.get("models", []) if isinstance(data, dict) else data
    if not isinstance(models, list):
        return []
    normalized = []
    for idx, model in enumerate(models):
        if not isinstance(model, dict) or not isinstance(model.get("slug"), str):
            continue
        description = model.get("description")
        short_description = " ".join(description.strip().splitlines()[:1]) if isinstance(description, str) else ""
        if len(short_description) > 160:
            short_description = short_description[:157].rstrip() + "..."
        priority = model.get("priority")
        normalized.append({
            "slug": model["slug"],
            "priority": priority if isinstance(priority, int) and not isinstance(priority, bool) else 9999 + idx,
            "visibility": model.get("visibility"),
            "upgrade": model.get("upgrade"),
            "default_reasoning_level": model.get("default_reasoning_level"),
            "supported_reasoning_levels": model.get("supported_reasoning_levels", []),
            "description": short_description,
            "_order": idx,
        })
    return normalized


def _is_legacy_model(model: Mapping[str, Any]) -> bool:
    desc = (model.get("description") or "").lower()
    return "legacy" in desc or "previous generation" in desc


def resolve_preset(
    preset: str,
    config: Mapping[str, Any] | None = None,
    models: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    config = config if isinstance(config, dict) else {}
    models = load_cached_models() if models is None else models
    active = sorted(
        (m for m in models if m.get("visibility") != "hide" and m.get("upgrade") is None),
        key=lambda m: (m.get("priority", 9999), m.get("_order", 0)),
    )
    preferred = [m for m in active if not _is_legacy_model(m)] or active
    active_slugs = {m["slug"] for m in active}

    def pick_standard() -> str | None:
        cfg_model = config.get("model")
        if isinstance(cfg_model, str) and cfg_model in active_slugs:
            return cfg_model
        for m in preferred:
            desc = (m.get("description") or "").lower()
            if not any(tok in desc for tok in ("most capable", "easier tasks", "simpler tasks")):
                return m["slug"]
        return preferred[0]["slug"] if preferred else (cfg_model if isinstance(cfg_model, str) else None)

    chosen = None
    if preset == "standard":
        chosen = pick_standard()
    elif preset == "deep":
        for m in preferred:
            desc = (m.get("description") or "").lower()
            if any(tok in desc for tok in ("most capable", "complex coding")):
                chosen = m["slug"]
                break
        if chosen is None:
            for m in preferred:
                slug = m["slug"].lower()
                if any(tok in slug for tok in ("astra", "pro", "max")):
                    chosen = m["slug"]
                    break
        if chosen is None:
            chosen = preferred[1]["slug"] if len(preferred) > 1 else pick_standard()
    elif preset == "fast":
        for m in preferred:
            desc = (m.get("description") or "").lower()
            if any(tok in desc for tok in ("easier tasks", "affordable", "simpler tasks")):
                chosen = m["slug"]
                break
        if chosen is None:
            for m in preferred:
                slug = m["slug"].lower()
                if any(tok in slug for tok in ("luna", "mini", "fast")):
                    chosen = m["slug"]
                    break
        if chosen is None:
            chosen = pick_standard()
    else:
        raise ValueError(f"unknown preset: {preset}")

    return {
        "preset": preset,
        "model": chosen,
        "default_effort": PRESET_DEFAULT_EFFORT[preset],
    }


def resolve_all_presets(
    config: Mapping[str, Any] | None = None,
    models: Sequence[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    config = read_config() if config is None else config
    models = load_cached_models() if models is None else models
    return {name: resolve_preset(name, config, models) for name in PRESETS}


def config_flags(args: argparse.Namespace) -> tuple[list[str], dict[str, Any]]:
    config = read_config()
    preset_name = getattr(args, "preset", None) or "standard"
    resolved = resolve_preset(preset_name, config, load_cached_models())
    flags = [] if args.no_isolate else ["--ignore-user-config"]

    effective_model = None
    if args.model is not None:
        flags += ["-m", args.model]
        effective_model = args.model
    elif getattr(args, "preset", None) is not None and resolved["model"]:
        flags += ["-m", resolved["model"]]
        effective_model = resolved["model"]
    elif not args.no_isolate and resolved["model"]:
        encoded_model = json.dumps(resolved["model"], ensure_ascii=False).replace("\x7f", r"\u007f")
        flags += ["-c", f"model={encoded_model}"]
        effective_model = resolved["model"]
    elif isinstance(config.get("model"), str):
        effective_model = config.get("model")

    effort = args.effort
    if effort is None and args.use_config_effort:
        cfg_effort = config.get("model_reasoning_effort")
        if isinstance(cfg_effort, str) and cfg_effort:
            effort = cfg_effort
    if not (isinstance(effort, str) and effort):
        effort = resolved["default_effort"]

    overrides = {
        "service_tier": args.tier if args.tier is not None or args.no_isolate else config.get("service_tier"),
        "model_reasoning_effort": effort,
    }
    for key, value in overrides.items():
        if isinstance(value, str):
            encoded = json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")
            flags += ["-c", f"{key}={encoded}"]

    features = config.get("features")
    if not args.no_isolate and isinstance(features, dict) and features.get("respect_system_proxy") is True:
        flags += ["-c", "features.respect_system_proxy=true"]

    allow_subagents = bool(getattr(args, "allow_codex_subagents", False))
    if allow_subagents:
        flags += ["-c", "features.multi_agent_v2=true"]
    else:
        flags += ["-c", "features.multi_agent=false", "-c", "features.multi_agent_v2=false"]

    run_meta = {
        "preset": preset_name,
        "model": effective_model,
        "effort": effort,
        "codex_subagents_allowed": allow_subagents,
    }
    return flags, run_meta


def probe(argv: Sequence[str], env: Mapping[str, str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
            errors="replace", timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(argv, 1, "", str(error))


def git(workspace: Path | str, env: Mapping[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return probe(["git", "-C", str(workspace), *args], env)


def supports_flag(help_result: subprocess.CompletedProcess[str], flag: str) -> bool:
    return help_result.returncode == 0 and bool(
        re.search(r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", help_result.stdout)
    )


def print_json(data: Any) -> None:
    print(json.dumps(data, separators=(",", ":")))


def doctor(args: argparse.Namespace) -> int:
    binary = resolve_codex_bin()
    env = build_subprocess_env()
    login = probe([binary, "login", "status"], env) if binary else None
    help_result = probe([binary, "exec", "--help"], env) if binary else None
    config = read_config()
    cached_models = load_cached_models()

    def version(argv: Sequence[str]) -> str | None:
        result = probe(argv, env)
        return (result.stdout or result.stderr).strip() if result.returncode == 0 else None

    report = {
        "ok": login is not None and login.returncode == 0,
        "codex_bin": binary,
        "codex_version": version([binary, "--version"]) if binary else None,
        "login_status": None if login is None else {
            "exit_code": login.returncode,
            "message": (login.stdout or login.stderr).strip(),
        },
        "git_version": version(["git", "--version"]),
        "python_version": version([sys.executable, "--version"]),
        "exec_flags": {flag: help_result is not None and supports_flag(help_result, flag)
                       for flag in EXEC_FLAGS},
        "config": {key: config[key] for key in CONFIG_KEYS if isinstance(config.get(key), str)},
        "presets": resolve_all_presets(config, cached_models),
    }
    if args.json:
        print_json(report)
    else:
        for key, value in report.items():
            rendered = json.dumps(value) if isinstance(value, dict) else value
            print(f"{key.replace('_', ' ').capitalize()}: {rendered if value is not None else 'unavailable'}")
    return 0 if report["ok"] else 1


def list_models(args: argparse.Namespace) -> int:
    cached = load_cached_models()
    presets = resolve_all_presets(read_config(), cached)
    report = [
        {
            "slug": model["slug"],
            "default_reasoning_level": model["default_reasoning_level"],
            "supported_reasoning_levels": model["supported_reasoning_levels"],
            "description": model["description"],
        }
        for model in cached
    ]
    if args.json:
        print_json({"presets": presets, "models": report})
    else:
        print("Resolved presets:")
        for name in PRESETS:
            info = presets[name]
            print(f"  {name}: model={info['model'] or 'default'} (default effort={info['default_effort']})")
        if report:
            print("Cached models:")
            for model in report:
                levels = json.dumps(model["supported_reasoning_levels"])
                print(f'  {model["slug"]} (default {model["default_reasoning_level"]}, supported {levels})')
                if model["description"]:
                    print(f'    {model["description"]}')
        else:
            print("No cached Codex models found.")
    return 0


def valid_session_id(value: Any) -> bool:
    return (
        isinstance(value, str) and bool(value.strip()) and not value.strip().startswith("-")
        and not any(ord(char) < 32 or ord(char) == 127 for char in value)
    )


def parse_events(path: Path | str) -> tuple[str | None, dict[str, int]]:
    session = None
    summed = dict.fromkeys(USAGE_KEYS, 0)
    last_usage = None
    completed = False
    with checked_path(path).open(encoding="utf-8", errors="replace") as events:
        for line in events:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if session is None:
                for field in ("session_id", "thread_id"):
                    if valid_session_id(event.get(field)):
                        session = event[field].strip()
                        break
            usage = event.get("usage")
            if not isinstance(usage, dict):
                continue
            counts = {
                key: usage[key] if type(usage.get(key)) is int and usage[key] >= 0 else 0
                for key in USAGE_KEYS
            }
            if type(usage.get("total_tokens")) is not int or usage["total_tokens"] < 0:
                counts["total_tokens"] = counts["input_tokens"] + counts["output_tokens"]
            last_usage = counts
            if event.get("type") == "turn.completed":
                completed = True
                for key in USAGE_KEYS:
                    summed[key] += counts[key]
    return session, summed if completed else (last_usage or summed)


def validate_json_schema(instance: Any, schema: Any, path: str = "root") -> None:
    """Validate basic Draft-07 object/array/scalar constraints without third-party libs."""
    if not isinstance(schema, dict):
        return
    expected_type = schema.get("type")
    if expected_type is not None:
        type_ok = {
            "object": isinstance(instance, dict),
            "array": isinstance(instance, list),
            "string": isinstance(instance, str),
            "integer": isinstance(instance, int) and not isinstance(instance, bool),
            "number": isinstance(instance, (int, float)) and not isinstance(instance, bool),
            "boolean": isinstance(instance, bool),
            "null": instance is None,
        }.get(expected_type, True)
        if not type_ok:
            raise ValueError(f"{path}: expected type {expected_type}")
    if "enum" in schema and instance not in schema["enum"]:
        raise ValueError(f"{path}: value not in enum {schema['enum']}")
    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                raise ValueError(f"{path}: missing required key '{req}'")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = sorted(set(instance.keys()) - set(props.keys()))
            if extra:
                raise ValueError(f"{path}: unexpected key(s): {', '.join(extra)}")
        for key, value in instance.items():
            if key in props:
                validate_json_schema(value, props[key], f"{path}.{key}")
    elif isinstance(instance, list) and isinstance(schema.get("items"), dict):
        item_schema = schema["items"]
        for idx, item in enumerate(instance):
            validate_json_schema(item, item_schema, f"{path}[{idx}]")


def review_prompt(args: argparse.Namespace, prompt: str) -> str:
    scope = []
    if args.base:
        scope.append(f"Review changes against the specified base ref ({args.base}) using git diff {args.base}...HEAD.")
    if args.uncommitted:
        scope.append("Review uncommitted changes, including staged, unstaged, and untracked files.")
    if args.adversarial and not (scope or prompt):
        scope.append("Audit the current workspace and its changes for actionable defects.")
    if prompt:
        scope.append(prompt)
    return "\n\n".join(scope)


def sidecar(out: Path, suffix: str) -> Path:
    return checked_path(out.with_name(out.name + suffix))


def session_meta_path(session_file: Path | None) -> Path | None:
    if session_file is None:
        return None
    if session_file.name.endswith(".session_id"):
        return checked_path(session_file.with_name(session_file.name[:-len(".session_id")] + ".session.json"))
    return checked_path(session_file.with_name(session_file.name + ".session.json"))


def read_session_meta(
    session_file: Path | None,
    expected_session_id: str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    meta_file = session_meta_path(session_file)
    if meta_file is None or not meta_file.is_file():
        return {}
    try:
        data = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        if strict:
            raise ValueError(f"corrupt session metadata at {meta_file}: {err}") from None
        return {}
    if not isinstance(data, dict):
        if strict:
            raise ValueError(f"invalid session metadata object at {meta_file}")
        return {}
    recorded_id = data.get("session_id")
    if expected_session_id and recorded_id and recorded_id != expected_session_id:
        if strict:
            raise ValueError(
                f"session metadata mismatch at {meta_file}: expected {expected_session_id}, found {recorded_id}"
            )
        return {}
    return data


def select_session(args: argparse.Namespace, session_file: Path | None) -> tuple[str, dict[str, Any]]:
    chosen_file = checked_path(args.session_file) if args.session_file is not None else session_file
    explicit_session = args.session is not None
    if explicit_session:
        target = args.session.strip()
    else:
        try:
            target = chosen_file.read_text(encoding="utf-8").strip() if chosen_file is not None else ""
        except FileNotFoundError:
            if args.session_file is not None:
                raise ValueError(f"session file does not exist: {chosen_file}") from None
            target = ""
        if not target and args.session_file is None and getattr(args, "allow_last", False):
            return "--last", {}
    if not valid_session_id(target):
        raise ValueError("a valid session ID is required (--session, --session-file, or <out>.session_id)")
    # For an explicit --session ID, ignore unrelated sidecar metadata unless its session_id matches.
    meta = read_session_meta(chosen_file, expected_session_id=target, strict=not explicit_session)
    return target, meta


def new_output_path() -> Path:
    directory = Path(tempfile.gettempdir()) / "antigravity-codex-delegate"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    chmod_private(directory, 0o700)
    stem = f"run-{int(time.time())}-{os.getpid()}"
    out = checked_path(directory / f"{stem}.md")
    try:
        fd = os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    except FileExistsError:
        fd, name = tempfile.mkstemp(prefix=f"{stem}-", suffix=".md", dir=directory)
        os.close(fd)
        return Path(name)
    return out


def worktree_record_path(common_dir: Path | str, worktree_path: Path | str) -> Path:
    digest = hashlib.sha256(str(Path(worktree_path).resolve()).encode("utf-8")).hexdigest()[:24]
    return checked_path(Path(common_dir) / "antigravity-codex-delegate-worktrees" / f"{digest}.json")


def read_worktree_record(common_dir: Path | str, worktree_path: Path | str) -> dict[str, Any] | None:
    path = worktree_record_path(common_dir, worktree_path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_worktree_record(
    common_dir: Path | str, worktree_path: Path | str, record: Mapping[str, Any]
) -> None:
    write_private_text(worktree_record_path(common_dir, worktree_path), json.dumps(record, indent=2) + "\n")


def create_managed_worktree(workspace: Path, env: Mapping[str, str]) -> tuple[Path, str, str, Path]:
    head = git(workspace, env, "rev-parse", "--verify", "HEAD")
    if head.returncode != 0:
        raise ValueError("--worktree requires a Git repository with at least one commit (HEAD)")
    base_commit = head.stdout.strip()
    common = git(workspace, env, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode != 0 or not common.stdout.strip():
        raise ValueError("could not resolve Git common directory for --worktree")
    common_dir = Path(common.stdout.strip()).resolve()
    root = Path(tempfile.gettempdir()) / "antigravity-codex-delegate-worktrees"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    chmod_private(root, 0o700)
    wt_parent = Path(tempfile.mkdtemp(prefix="wt-", dir=root))
    worktree_dir = wt_parent / "checkout"
    branch = f"codex-orch-{int(time.time())}-{os.getpid()}"
    # Disable hooks and all configured filter drivers during managed checkout.
    filter_overrides = [
        "-c", "filter.lfs.smudge=",
        "-c", "filter.lfs.process=",
        "-c", "filter.lfs.required=false",
    ]
    filters = git(workspace, env, "config", "--get-regexp", r"^filter\.[^.]+\.(smudge|clean|process|required)$")
    if filters.returncode == 0:
        for line in filters.stdout.splitlines():
            key = line.split(None, 1)[0]
            if key.endswith(".required"):
                filter_overrides.extend(("-c", f"{key}=false"))
            elif key.endswith((".smudge", ".clean", ".process")):
                filter_overrides.extend(("-c", f"{key}="))
    added = git(
        workspace, env,
        "-c", f"core.hooksPath={os.devnull}",
        *filter_overrides,
        "worktree", "add", "-b", branch, str(worktree_dir), base_commit,
    )
    if added.returncode != 0:
        shutil.rmtree(wt_parent, ignore_errors=True)
        raise ValueError(added.stderr.strip() or f"failed to create Git worktree at {worktree_dir}")
    resolved_wt = worktree_dir.resolve()
    try:
        write_worktree_record(common_dir, resolved_wt, {
            "worktree_path": str(resolved_wt),
            "branch": branch,
            "base_commit": base_commit,
            "source_workspace": str(workspace),
            "created_at": int(time.time()),
        })
    except BaseException:
        git(common_dir, env, "worktree", "remove", "--force", "--", str(resolved_wt))
        git(common_dir, env, "branch", "-D", "--", branch)
        shutil.rmtree(wt_parent, ignore_errors=True)
        raise
    return resolved_wt, branch, base_commit, common_dir


def git_summary(workspace: Path, env: Mapping[str, str], base_ref: str = "HEAD") -> tuple[str, str, str]:
    def output(*args: str) -> str:
        result = git(workspace, env, *args)
        return result.stdout if result.returncode == 0 else ""

    status = output("status", "--short")
    stat = output("diff", "--no-ext-diff", "--no-textconv", "--stat", base_ref)
    diff = output("diff", "--no-ext-diff", "--no-textconv", base_ref).splitlines()
    preview = diff[:120]
    if len(diff) > 120:
        preview.append("... (diff truncated after 120 lines)")
    return status.rstrip("\n"), stat.rstrip("\n"), "\n".join(preview)


def run_agent(args: argparse.Namespace) -> int:
    mode = args.mode
    continuing = mode in ("resume", "fork")
    workspace = Path(args.workspace).expanduser().resolve()
    if not workspace.is_dir():
        raise ValueError(f"workspace is not a directory: {workspace}")
    if args.timeout <= 0:
        raise ValueError("--timeout must be greater than zero")
    if args.model is not None and (not args.model.strip() or args.model.startswith("-")):
        raise ValueError("--model requires a model name")
    if mode == "review":
        if args.base and args.uncommitted:
            raise ValueError("--base and --uncommitted are mutually exclusive")
        if not any((
            args.prompt is not None, args.prompt_file is not None, args.base, args.uncommitted, args.adversarial
        )):
            raise ValueError("review requires --prompt, --prompt-file, --base, --uncommitted, or --adversarial")

    prompt = args.prompt or ""
    prompt_file = None
    if args.prompt_file is not None:
        prompt_file = checked_path(args.prompt_file)
        prompt = prompt_file.read_text(encoding="utf-8")

    schema = args.schema
    if schema is None and args.structured:
        if mode == "review":
            name = "review.schema.json"
        elif mode == "deliberate":
            name = "debate.schema.json"
        else:
            name = "report.schema.json"
        schema = Path(__file__).resolve().parent.parent / "resources" / name
    schema_obj = None
    if schema is not None:
        schema = checked_path(schema)
        if not schema.is_file():
            raise ValueError(f"output schema does not exist: {schema}")
        try:
            schema_obj = json.loads(schema.read_text(encoding="utf-8"))
        except ValueError as err:
            raise ValueError(f"invalid output schema JSON at {schema}: {err}") from None

    out = checked_path(args.out) if args.out is not None else None
    if mode == "review" and out is not None and (
        out.resolve().is_relative_to(workspace) or out.parent.resolve().is_relative_to(workspace)
    ):
        raise ValueError("review --out must be outside the audited workspace")
    if not continuing and out is not None and out.exists() and not getattr(args, "overwrite", False):
        raise ValueError(f"output file already exists: {out} (pass --overwrite or use a fresh path)")

    target, session_meta = (
        select_session(args, sidecar(out, ".session_id") if out else None) if continuing else (None, {})
    )

    effective_workspace = workspace
    if continuing and session_meta.get("workspace"):
        recorded_ws = Path(session_meta["workspace"]).resolve()
        recorded_src = Path(session_meta.get("source_workspace", recorded_ws)).resolve()
        if workspace not in (recorded_ws, recorded_src):
            raise ValueError(
                f"session workspace mismatch: requested {workspace}, recorded {recorded_ws}"
            )
        if not recorded_ws.is_dir():
            raise ValueError(f"recorded session workspace no longer exists: {recorded_ws}")
        effective_workspace = recorded_ws

    env = build_subprocess_env()
    repo_check = git(effective_workspace, env, "rev-parse", "--is-inside-work-tree")
    is_git_repo = repo_check.returncode == 0 and repo_check.stdout.strip() == "true"

    if mode == "review" and (args.base or args.uncommitted):
        if not is_git_repo:
            raise ValueError("review --base/--uncommitted requires a Git working tree")
        if args.base:
            ref_check = git(effective_workspace, env, "rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}")
            if ref_check.returncode != 0:
                raise ValueError(f"invalid or unknown --base git ref: {args.base}")

    worktree = getattr(args, "worktree", False)
    if worktree and not is_git_repo:
        raise ValueError("--worktree requires a Git working tree")

    binary = resolve_codex_bin()
    if binary is None:
        if worktree:
            raise ValueError("--worktree requires an installed Codex CLI")
        print("codex was not found on PATH or in the fallback directories", file=sys.stderr)
        return 1

    using_default_out = out is None
    if using_default_out:
        out = new_output_path()
        if mode == "review" and out.parent.resolve().is_relative_to(workspace):
            out.unlink(missing_ok=True)
            raise ValueError("review temp output directory must be outside the audited workspace")

    session_file = sidecar(out, ".session_id")
    session_meta_file = session_meta_path(session_file)
    files = (out, sidecar(out, ".events.jsonl"), sidecar(out, ".log"), session_file)
    all_written = (*files, session_meta_file)
    codex_home = Path.home() / ".codex"
    session_input = checked_path(args.session_file) if getattr(args, "session_file", None) is not None else None
    inputs = [prompt_file, schema, session_input, codex_home / "config.toml", codex_home / "models_cache.json"]
    for index, path in enumerate(all_written):
        if path.is_dir():
            raise ValueError(f"output artifact is a directory: {path}")
        if any(source is not None and same_path(path, source) for source in [*inputs, *all_written[:index]]):
            raise ValueError(f"output artifact overlaps an input or another artifact: {path}")

    read_only = mode in ("review", "deliberate") or getattr(args, "read_only", False)
    sandbox = ["-s", "read-only"] if read_only else ["--approve-for-me"]
    overrides, run_meta = config_flags(args)
    if getattr(args, "round", None) is not None:
        run_meta["debate_round"] = args.round
    if getattr(args, "persona", None):
        run_meta["persona"] = args.persona

    stage_dir = Path(tempfile.mkdtemp(prefix="codex-orch-stage-"))
    chmod_private(stage_dir, 0o700)
    if mode == "review" and stage_dir.resolve().is_relative_to(workspace):
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise ValueError("review staging directory must be outside the audited workspace")
    stage_out = stage_dir / "out.md"
    stage_events = stage_dir / "events.jsonl"
    stage_log = stage_dir / "run.log"

    out.parent.mkdir(parents=True, exist_ok=True)
    lock = sidecar(out, ".lock")
    try:
        with lock.open("xb"):
            pass
    except FileExistsError:
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise ValueError(f"output is locked by another run: {lock}") from None

    worktree_branch = None
    base_commit = None
    try:
        if not continuing and not using_default_out and out.exists() and not getattr(args, "overwrite", False):
            raise ValueError(f"output file already exists: {out} (pass --overwrite or use a fresh path)")
        if continuing:
            rechecked_target, rechecked_meta = select_session(args, files[3])
            if rechecked_target != target or rechecked_meta != session_meta:
                raise ValueError("session target or metadata changed while preparing to run")
        if worktree:
            effective_workspace, worktree_branch, base_commit, _ = create_managed_worktree(workspace, env)

        argv = [binary, "exec", *sandbox, "--color", "never"]
        if continuing:
            argv += ["-C", str(effective_workspace), mode]
        argv += ["--json", "-o", str(stage_out)]
        if schema is not None:
            argv += ["--output-schema", str(schema)]
        argv += overrides
        if not is_git_repo:
            argv.append("--skip-git-repo-check")
        if continuing:
            argv += [target, "-"]
        elif mode == "review":
            argv.append(ADVERSARIAL_HEADER if args.adversarial else REVIEW_HEADER)
            prompt = review_prompt(args, prompt)
        elif mode == "deliberate":
            argv.append(DELIBERATE_HEADER)
        else:
            argv.append(PROMPT_HEADER)

        prompt_bytes = prompt.encode("utf-8")
        return collect_run(
            args, argv, env, workspace, effective_workspace, prompt_bytes, files,
            (stage_out, stage_events, stage_log), schema_obj, is_git_repo,
            worktree_branch, base_commit, run_meta,
        )
    finally:
        lock.unlink(missing_ok=True)
        shutil.rmtree(stage_dir, ignore_errors=True)


def collect_run(
    args: argparse.Namespace,
    argv: list[str],
    env: Mapping[str, str],
    source_workspace: Path,
    effective_workspace: Path,
    prompt: bytes,
    files: tuple[Path, Path, Path, Path],
    staged_files: tuple[Path, Path, Path],
    schema_obj: dict[str, Any] | None,
    is_git_repo: bool,
    worktree_branch: str | None,
    base_commit: str | None,
    run_meta: dict[str, Any],
) -> int:
    mode = args.mode
    out, events_file, log_file, session_file = files
    stage_out, stage_events, stage_log = staged_files

    started = time.monotonic()
    telemetry_mod = None
    run_id = f"{os.getpid()}-{int(time.time() * 1000)}"
    try:
        script_dir = str(Path(__file__).resolve().parent)
        if script_dir not in sys.path:
            sys.path.insert(0, script_dir)
        import telemetry as _telemetry  # type: ignore

        telemetry_mod = _telemetry
        active_meta: dict[str, Any] = {
            "pid": os.getpid(),
            "mode": mode,
            "preset": run_meta["preset"],
            "model": run_meta["model"],
            "effort": run_meta["effort"],
            "workspace": str(source_workspace),
            "events_file": str(stage_events),
        }
        if run_meta.get("debate_round") is not None:
            active_meta["debate_round"] = run_meta["debate_round"]
        if run_meta.get("persona"):
            active_meta["persona"] = run_meta["persona"]
        telemetry_mod.write_active_run(run_id, active_meta)
    except Exception:
        telemetry_mod = None

    with stage_events.open("xb") as events, stage_log.open("xb") as log:
        chmod_private(stage_events)
        chmod_private(stage_log)
        try:
            result = subprocess.run(
                argv, cwd=effective_workspace, env=env, input=prompt, stdout=events, stderr=log,
                timeout=args.timeout,
            )
            exit_code = result.returncode if result.returncode >= 0 else 128 - result.returncode
        except subprocess.TimeoutExpired:
            log.write(f"Codex timed out after {args.timeout} seconds.\n".encode())
            exit_code = 124
        except OSError as error:
            log.write(f"Could not launch Codex: {error}\n".encode())
            exit_code = 1
        finally:
            if telemetry_mod is not None:
                try:
                    telemetry_mod.remove_active_run(run_id)
                except Exception:
                    pass
    elapsed = round(time.monotonic() - started, 3)

    write_private_bytes(events_file, stage_events.read_bytes())
    write_private_bytes(log_file, stage_log.read_bytes())

    session_id, usage = parse_events(events_file)
    if session_id is not None:
        write_private_text(session_file, f"{session_id}\n")
        meta = {
            "session_id": session_id,
            "workspace": str(effective_workspace),
            "source_workspace": str(source_workspace),
        }
        write_private_text(session_meta_path(session_file), json.dumps(meta, indent=2) + "\n")
    elif mode == "fork":
        session_file.unlink(missing_ok=True)
        meta_path = session_meta_path(session_file)
        if meta_path is not None:
            meta_path.unlink(missing_ok=True)

    result_text = ""
    if stage_out.is_file():
        raw_bytes = stage_out.read_bytes()
        if raw_bytes or exit_code == 0 or not out.exists():
            write_private_bytes(out, raw_bytes)
        result_text = raw_bytes.decode("utf-8", errors="replace")
    elif not out.exists():
        result_text = ""

    parsed_result = result_text
    schema_error = None
    if schema_obj is not None:
        if not result_text.strip():
            schema_error = "structured output is empty or missing"
        else:
            try:
                parsed_result = json.loads(result_text)
                validate_json_schema(parsed_result, schema_obj)
            except ValueError as err:
                schema_error = f"structured output schema validation failed: {err}"
        if schema_error is not None and exit_code == 0:
            exit_code = 3

    report = {
        "ok": exit_code == 0 and schema_error is None,
        "mode": mode,
        "exit_code": exit_code,
        "elapsed_sec": elapsed,
        "preset": run_meta["preset"],
        "model": run_meta["model"],
        "effort": run_meta["effort"],
        "codex_subagents_allowed": run_meta["codex_subagents_allowed"],
        "session_id": session_id,
        "effective_workspace": str(effective_workspace),
        "out_file": str(out),
        "events_file": str(events_file),
        "log_file": str(log_file),
        "usage": usage,
        "result": parsed_result,
    }
    if schema_error is not None:
        report["schema_error"] = schema_error
    if run_meta.get("debate_round") is not None:
        report["debate_round"] = run_meta["debate_round"]
    if run_meta.get("persona"):
        report["persona"] = run_meta["persona"]
    if worktree_branch is not None:
        report["worktree_path"] = str(effective_workspace)
        report["worktree_branch"] = worktree_branch
        report["base_commit"] = base_commit
    if mode == "execute":
        diff_base = base_commit or "HEAD"
        status, stat, preview = git_summary(effective_workspace, env, diff_base) if is_git_repo else ("", "", "")
        report.update(git_status=status, git_diff_stat=stat, git_diff_preview=preview)

    try:
        script_dir = str(Path(__file__).resolve().parent)
        if script_dir not in sys.path:
            sys.path.insert(0, script_dir)
        import telemetry  # type: ignore

        telemetry.append_event(telemetry.event_from_codex_report(report, parsed_result, source_workspace))
    except Exception:
        pass

    if args.json_result:
        print_json(report)
    else:
        print(f"{mode} exited {exit_code} in {elapsed:.3f}s")
        if worktree_branch is not None:
            print(f"Worktree: {effective_workspace} (branch {worktree_branch}, base {base_commit})")
        if session_id is not None:
            print(f"Session: {session_id}")
        if usage["total_tokens"]:
            print(f'Tokens: {usage["total_tokens"]} total, {usage["cached_input_tokens"]} cached input')
        print(f"Output: {out}\nEvents: {events_file}\nLog: {log_file}")
        if schema_error is not None:
            print(f"SchemaError: {schema_error}", file=sys.stderr)
        if parsed_result != "":
            print(parsed_result if isinstance(parsed_result, str) else json.dumps(parsed_result, indent=2))
        if mode == "execute":
            for detail in (status, stat, preview):
                if detail:
                    print(detail)
    if args.verbose:
        print(checked_path(log_file).read_text(encoding="utf-8", errors="replace"), end="", file=sys.stderr)
    return exit_code


def cleanup_worktree(args: argparse.Namespace) -> int:
    workspace = Path(args.path).expanduser().resolve()
    env = build_subprocess_env()
    report = {"ok": False, "path": str(workspace), "removed": False, "branch_deleted": None}

    def finish(code: int, message: str) -> int:
        report.update(ok=code == 0, error=message if code else None)
        if args.json:
            print_json(report)
        else:
            print(message, file=sys.stderr if code else sys.stdout)
        return code

    dirs = git(workspace, env, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir")
    paths = dirs.stdout.splitlines()
    if dirs.returncode or len(paths) != 2:
        return finish(2, f"could not identify a linked Git worktree at {workspace}")
    git_dir, common_dir = (Path(path).resolve() for path in paths)
    if git_dir == common_dir:
        return finish(2, f"refusing to remove the main Git checkout at {workspace}")
    top = git(workspace, env, "rev-parse", "--show-toplevel")
    if top.returncode or Path(top.stdout.rstrip("\n")).resolve() != workspace:
        return finish(2, f"path must be the root of the linked worktree: {workspace}")
    state = state_path()
    if any(path.is_relative_to(workspace) for path in (state, state.resolve())):
        return finish(2, "refusing to remove a worktree containing the Codex state database")

    record = read_worktree_record(common_dir, workspace)
    if record is None and not args.force:
        return finish(2, f"worktree was not created by codex_runner: {workspace} (use --force to remove)")

    status = git(workspace, env, "status", "--porcelain", "--untracked-files=normal", "--ignored=matching")
    if status.returncode:
        return finish(2, f"could not check worktree status at {workspace}")
    if status.stdout and not args.force:
        return finish(2, f"worktree has local or ignored changes: {workspace} (use --force to remove it)")

    branch = None
    if args.delete_branch:
        head = git(workspace, env, "symbolic-ref", "--quiet", "HEAD")
        if head.returncode == 0 and head.stdout.startswith("refs/heads/"):
            branch = head.stdout.rstrip("\n").removeprefix("refs/heads/")
        elif head.returncode != 1:
            return finish(2, f"could not determine the worktree branch at {workspace}")
        if branch and record and record.get("branch") and branch != record["branch"] and not args.force:
            return finish(
                2,
                f"worktree branch mismatch (expected {record['branch']}, found {branch}; use --force to delete)",
            )

    force = ["--force"] if args.force else []
    removed = git(common_dir, env, "worktree", "remove", *force, "--", str(workspace))
    if removed.returncode:
        return finish(1, removed.stderr.strip() or f"could not remove worktree {workspace}")

    parent = workspace.parent
    if parent.name.startswith("wt-") and parent.parent.name == "antigravity-codex-delegate-worktrees":
        try:
            parent.rmdir()
        except OSError:
            pass

    worktree_record_path(common_dir, workspace).unlink(missing_ok=True)

    report["removed"] = True
    message = f"Removed worktree {workspace}"
    if branch:
        deleted = git(common_dir, env, "branch", "-D" if args.force else "-d", "--", branch)
        if deleted.returncode:
            return finish(1, f"{message}. Could not delete branch {branch}: {deleted.stderr.strip()}")
        report["branch_deleted"] = branch
        message += f" and deleted branch {branch}"
    return finish(0, message)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("doctor", help="check tools, login, and Codex CLI support").add_argument("--json", action="store_true")
    modes.add_parser("list-models", help="list locally cached models").add_argument("--json", action="store_true")

    help_text = {
        "execute": "implement a task",
        "review": "review a workspace in the read-only sandbox",
        "deliberate": "deliberate on a topic in the read-only sandbox",
        "resume": "continue a Codex session",
        "fork": "fork a Codex session",
    }
    for mode, help_description in help_text.items():
        command = modes.add_parser(mode, help=help_description, description=help_description)
        command.add_argument("--workspace", default=".", metavar="DIR")
        prompt = command.add_mutually_exclusive_group(required=mode != "review")
        prompt.add_argument("--prompt", metavar="TEXT")
        prompt.add_argument("--prompt-file", type=Path, metavar="PATH")
        command.add_argument("--out", type=Path, metavar="PATH")
        if mode in ("execute", "review", "deliberate"):
            command.add_argument("--overwrite", action="store_true")
        command.add_argument("--preset", choices=PRESETS, help="model/effort preset (fast, standard, deep)")
        command.add_argument("--model")
        command.add_argument("--effort", choices=EFFORTS)
        command.add_argument("--use-config-effort", action="store_true")
        command.add_argument("--tier")
        command.add_argument("--allow-codex-subagents", action="store_true")
        command.add_argument("--structured", action="store_true")
        command.add_argument("--schema", type=Path, metavar="PATH")
        command.add_argument("--timeout", type=int, default=600, metavar="SEC")
        command.add_argument("--no-isolate", action="store_true")
        command.add_argument("--verbose", action="store_true")
        command.add_argument("--json-result", action="store_true")
        if mode in ("deliberate", "resume", "fork"):
            command.add_argument(
                "--round",
                type=int,
                default=1 if mode == "deliberate" else None,
                metavar="N",
                help="debate round number (for deliberate/resume/fork telemetry)",
            )
            command.add_argument(
                "--persona",
                default=None,
                metavar="NAME",
                help="assigned debate persona identifier",
            )
        if mode == "execute":
            command.add_argument("--worktree", action="store_true")
        elif mode == "review":
            scope = command.add_mutually_exclusive_group()
            scope.add_argument("--base", metavar="BRANCH")
            scope.add_argument("--uncommitted", action="store_true")
            command.add_argument("--adversarial", action="store_true")
        elif mode in ("resume", "fork"):
            command.add_argument("--read-only", action="store_true")
            command.add_argument("--session-file", type=Path, metavar="PATH")
            target = command.add_mutually_exclusive_group() if mode == "resume" else command
            target.add_argument("--session", metavar="ID")
            if mode == "resume":
                target.add_argument("--allow-last", action="store_true")

    cleanup = modes.add_parser("cleanup-worktree", help="remove a linked Git worktree")
    cleanup.add_argument("path", type=Path)
    cleanup.add_argument("--delete-branch", action="store_true")
    cleanup.add_argument("--force", action="store_true")
    cleanup.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = {"doctor": doctor, "list-models": list_models, "cleanup-worktree": cleanup_worktree}
    try:
        return handler.get(args.mode, run_agent)(args)
    except (OSError, ValueError) as error:
        print(f"{args.mode}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
