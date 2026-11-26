"""Zero-API-cost multi-subscription CLI router and per-channel concurrency pool."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import shutil
import signal
import tempfile
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Type

from pydantic import BaseModel

ROLE_ROUTING_DEFAULTS: Dict[str, List[str]] = {
    "framing": ["agy", "gemini", "codex", "claude", "glm"],
    "reasoning": ["agy", "claude", "gemini", "codex", "glm"],
    "chinese_editorial": ["agy", "claude", "glm", "codex"],
    "repair": ["agy", "gemini", "codex", "claude", "glm"],
    "web_deliverable": ["agy", "claude", "gemini", "codex", "glm"],
    "slide_image": ["codex"],
    "vision_qa": ["agy", "gemini", "claude", "codex"],
}

ALLOWED_ENV_KEYS = {
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TERM",
    "LC_ALL",
    "LC_CTYPE",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "CODEX_HOME",
    "TMPDIR",
    "LANG",
    "SSL_CERT_FILE",
    "NODE_EXTRA_CA_CERTS",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "AGY_HOME",
    "GEMINI_CLI_HOME",
    "GLM_MODEL",
    "GLM_NODE",
    "GLM_DIR",
}

CHANNEL_ALIASES = {
    "codex_cli": "codex",
    "codex_login": "codex",
    "claude_cli": "claude",
    "claude_login": "claude",
    "google": "agy",
    "glm-run": "glm",
    "glm_run": "glm",
    "glm-5.4": "glm",
    "glm5.4": "glm",
    "glm_login": "glm",
}


def _resolve_bin(env_name: str, cmd_name: str, fallbacks: Sequence[str]) -> str:
    env_val = (os.getenv(env_name) or "").strip()
    candidates = [env_val, shutil.which(cmd_name) or "", *fallbacks]
    for item in candidates:
        if item and Path(item).expanduser().is_file():
            return str(Path(item).expanduser())
    return ""


def _channel_slots(channel: str) -> int:
    raw = os.getenv(f"NBPPT_SLOTS_{channel.upper()}", "1").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


def _has_cc_switch_provider() -> bool:
    db_path = Path.home() / ".cc-switch" / "cc-switch.db"
    if not db_path.is_file():
        return False
    try:
        import sqlite3

        conn = sqlite3.connect(str(db_path))
        try:
            rows = conn.execute("SELECT name, settings_config FROM providers").fetchall()
        finally:
            conn.close()
        for name, cfg_str in rows:
            if name not in ("Zhipu GLM", "MiniMax"):
                continue
            env = json.loads(cfg_str).get("env", {})
            if (env.get("ANTHROPIC_AUTH_TOKEN") or env.get("ANTHROPIC_API_KEY")) and env.get("ANTHROPIC_BASE_URL"):
                return True
    except Exception:
        return False
    return False


def _codex_logged_in() -> bool:
    auth_file = Path.home() / ".codex" / "auth.json"
    if not auth_file.is_file():
        return False
    try:
        data = json.loads(auth_file.read_text(encoding="utf-8"))
        return bool(data.get("tokens") or data.get("OPENAI_API_KEY"))
    except Exception:
        return False


def detect_subscription_channels() -> Dict[str, Dict[str, Any]]:
    """Detect locally installed subscription CLIs without exposing any credentials."""
    home = Path.home()
    assume_login = os.getenv("NBPPT_ASSUME_CLI_LOGIN", "false").lower() == "true"

    agy_bin = _resolve_bin(
        "AGY_BIN",
        "agy",
        [str(home / ".local" / "bin" / "agy"), "/usr/local/bin/agy", "/opt/homebrew/bin/agy"],
    )
    gemini_bin = _resolve_bin(
        "GEMINI_BIN",
        "gemini",
        ["/opt/homebrew/bin/gemini", "/usr/local/bin/gemini", "/usr/bin/gemini"],
    )
    codex_bin = _resolve_bin(
        "CODEX_BIN",
        "codex",
        [
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
            str(home / ".local" / "bin" / "codex"),
            "/usr/local/bin/codex",
            "/usr/bin/codex",
            "/opt/homebrew/bin/codex",
        ],
    )
    claude_bin = _resolve_bin(
        "CLAUDE_BIN",
        "claude",
        [str(home / ".local" / "bin" / "claude"), "/usr/local/bin/claude", "/usr/bin/claude", "/opt/homebrew/bin/claude"],
    )
    glm_bin = _resolve_bin(
        "GLM_RUN_BIN",
        "glm-run",
        [str(home / "bin" / "glm-run"), "/usr/local/bin/glm-run"],
    )

    google_auth_exists = (home / ".gemini").is_dir() or (home / ".t3").is_dir()
    claude_auth_exists = (home / ".claude" / ".credentials.json").is_file() or (home / ".claude.json").is_file()
    glm_available = _has_cc_switch_provider()
    glm_run_auth_exists = (
        (home / ".config" / "glm-run" / "zcode-home").is_dir()
        or (home / ".config" / "glm-run" / "credential.secret").is_file()
    )

    return {
        "agy": {
            "channel": "agy",
            "label": "Google Antigravity CLI (agy)",
            "binary": agy_bin,
            "available": bool(agy_bin),
            "logged_in": bool(agy_bin) and (assume_login or google_auth_exists),
            "cost_mode": "subscription",
            "slots": _channel_slots("agy"),
            "best_for": ["framing", "reasoning", "repair", "web_deliverable", "vision_qa"],
        },
        "gemini": {
            "channel": "gemini",
            "label": "Google Gemini CLI",
            "binary": gemini_bin,
            "available": bool(gemini_bin),
            "logged_in": bool(gemini_bin) and (assume_login or google_auth_exists),
            "cost_mode": "subscription",
            "slots": _channel_slots("gemini"),
            "best_for": ["framing", "reasoning", "repair", "web_deliverable", "vision_qa"],
        },
        "codex": {
            "channel": "codex",
            "label": "OpenAI Codex CLI (image_gen)",
            "binary": codex_bin,
            "available": bool(codex_bin),
            "logged_in": bool(codex_bin) and (assume_login or _codex_logged_in()),
            "cost_mode": "subscription",
            "slots": _channel_slots("codex"),
            "best_for": ["slide_image", "overview_image", "reasoning"],
        },
        "claude": {
            "channel": "claude",
            "label": "Anthropic Claude CLI",
            "binary": claude_bin,
            "available": bool(claude_bin),
            "logged_in": bool(claude_bin) and (assume_login or claude_auth_exists),
            "cost_mode": "subscription",
            "slots": _channel_slots("claude"),
            "best_for": ["reasoning", "native_pptx", "web_deliverable"],
        },
        "glm": {
            "channel": "glm",
            "label": "Zhipu GLM-5.4 Coding Plan (glm-run)",
            "binary": glm_bin,
            "available": bool(glm_bin),
            "logged_in": bool(glm_bin) and (assume_login or glm_run_auth_exists),
            "cost_mode": "subscription",
            "slots": _channel_slots("glm"),
            "best_for": ["chinese_editorial", "reasoning", "framing", "web_deliverable"],
        },
        "glm_coding": {
            "channel": "glm_coding",
            "label": "cc-switch 包月订阅 (GLM / MiniMax)",
            "binary": claude_bin if glm_available else "",
            "available": bool(claude_bin and glm_available),
            "logged_in": bool(claude_bin and glm_available),
            "cost_mode": "subscription",
            "slots": _channel_slots("glm_coding"),
            "best_for": ["repair", "cleanup"],
        },
    }


def select_channel(
    role: str,
    preferred: str = "auto",
    detected: Optional[Dict[str, Dict[str, Any]]] = None,
    allow_fallback: bool = True,
) -> str:
    """Pick the best available subscription channel for a given task role."""
    channels = detected if detected is not None else detect_subscription_channels()
    pref = CHANNEL_ALIASES.get(preferred.strip().lower(), preferred.strip().lower()) if preferred else "auto"

    if pref != "auto":
        info = channels.get(pref)
        if info and info.get("available"):
            return pref
        if preferred.strip().lower() == "google":
            for g in ("agy", "gemini"):
                if channels.get(g, {}).get("available"):
                    return g
        if not allow_fallback:
            raise RuntimeError(f"指定的订阅通道 {preferred} 当前不可用")

    priority = ROLE_ROUTING_DEFAULTS.get(role, ["agy", "gemini", "codex", "claude"])
    for ch in priority:
        info = channels.get(ch)
        if info and info.get("available") and info.get("logged_in"):
            return ch
    for ch in priority:
        info = channels.get(ch)
        if info and info.get("available"):
            return ch
    raise RuntimeError(f"角色 {role} 没有可用的订阅 CLI 通道")


class SubscriptionChannelPool:
    """Isolated per-channel semaphore pool so Codex image_gen never blocks text/web tracks."""

    def __init__(self, slot_overrides: Optional[Dict[str, int]] = None):
        self._slot_overrides = dict(slot_overrides or {})
        self._semaphores: Dict[tuple, asyncio.Semaphore] = {}
        self._active: Dict[str, int] = {}
        self._waiting: Dict[str, int] = {}

    def _slots_for(self, channel: str) -> int:
        if channel in self._slot_overrides:
            return max(1, int(self._slot_overrides[channel]))
        return _channel_slots(channel)

    def _get_semaphore(self, channel: str) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        slots = self._slots_for(channel)
        key = (channel, id(loop), slots)
        sem = self._semaphores.get(key)
        if sem is None:
            sem = asyncio.Semaphore(slots)
            self._semaphores[key] = sem
        return sem

    @asynccontextmanager
    async def acquire(self, channel: str) -> AsyncIterator[str]:
        sem = self._get_semaphore(channel)
        self._waiting[channel] = self._waiting.get(channel, 0) + 1
        await sem.acquire()
        self._waiting[channel] = max(0, self._waiting.get(channel, 1) - 1)
        self._active[channel] = self._active.get(channel, 0) + 1
        try:
            yield channel
        finally:
            self._active[channel] = max(0, self._active.get(channel, 1) - 1)
            sem.release()

    def snapshot(self, detected: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
        channels = detected if detected is not None else detect_subscription_channels()
        view = {}
        for name, info in channels.items():
            view[name] = {
                **info,
                "slots": self._slots_for(name),
                "active": self._active.get(name, 0),
                "waiting": self._waiting.get(name, 0),
            }
        return {
            "cost_mode": "subscription_only",
            "estimated_api_cost_usd": 0.0,
            "channels": view,
            "routing": ROLE_ROUTING_DEFAULTS,
        }


CHANNEL_POOL = SubscriptionChannelPool()


def _strict_schema(model_cls: Type[BaseModel]) -> Dict[str, Any]:
    schema = model_cls.model_json_schema()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                node["required"] = list(node.get("properties", {}))
                node["additionalProperties"] = False
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return schema


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]*?)```", stripped, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return stripped


def _extract_candidates(payload: Any) -> List[Any]:
    out: List[Any] = [payload]
    if isinstance(payload, dict):
        for key in ("structured_output", "result", "response", "text", "content", "output", "message", "data"):
            if key in payload and payload[key] is not None:
                out.extend(_extract_candidates(payload[key]))
    elif isinstance(payload, list):
        for item in payload:
            out.extend(_extract_candidates(item))
    elif isinstance(payload, str):
        stripped = payload.strip()
        try:
            parsed = json.loads(stripped)
            if parsed != payload:
                out.extend(_extract_candidates(parsed))
                return out
        except Exception:
            pass
        cleaned = _strip_fences(stripped)
        if cleaned != stripped:
            out.extend(_extract_candidates(cleaned))
            return out
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(cleaned):
            if ch in "{[":
                try:
                    obj, _ = decoder.raw_decode(cleaned[idx:])
                    if obj != payload:
                        out.extend(_extract_candidates(obj))
                    break
                except json.JSONDecodeError:
                    continue
    return out


def extract_json_payload(raw_text: str, model_cls: Type[BaseModel]) -> BaseModel:
    """Parse raw CLI stdout (bare JSON, envelope object, or fenced JSON) into model_cls."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("订阅模型返回为空，未输出有效 JSON")

    try:
        return model_cls.model_validate_json(text)
    except Exception:
        pass

    for candidate in _extract_candidates(text):
        try:
            if isinstance(candidate, str):
                return model_cls.model_validate_json(candidate)
            if isinstance(candidate, dict):
                return model_cls.model_validate(candidate)
        except Exception:
            continue

    raise ValueError("无法将订阅模型返回解析为目标结构")


def _resolve_candidate_channels(
    role: str, preferred: str, detected: Dict[str, Any]
) -> List[str]:
    primary = select_channel(role=role, preferred=preferred, detected=detected)
    pref = CHANNEL_ALIASES.get(preferred.strip().lower(), preferred.strip().lower()) if preferred else "auto"
    if pref != "auto":
        return [primary]
    channels = detected.get("channels") if isinstance(detected.get("channels"), dict) else detected
    priority = ROLE_ROUTING_DEFAULTS.get(role, ["agy", "gemini", "codex", "claude"])
    ordered = [primary]
    for logged_only in (True, False):
        for ch in priority:
            info = channels.get(ch)
            if not info or not info.get("available"):
                continue
            if logged_only and not info.get("logged_in"):
                continue
            if ch not in ordered:
                ordered.append(ch)
    return ordered


async def _run_channel_once(
    channel: str,
    binary: str,
    prompt: str,
    model_cls: Type[BaseModel],
    *,
    timeout: float,
    resolved_images: Sequence[Path],
    schema: Dict[str, Any],
    env: Dict[str, str],
    active_pool: SubscriptionChannelPool,
) -> BaseModel:
    async with active_pool.acquire(channel):
        with tempfile.TemporaryDirectory(prefix=f"nbppt-{channel}-") as tmp:
            tmp_dir = Path(tmp)
            schema_file = tmp_dir / "schema.json"
            schema_file.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
            output_file = tmp_dir / "result.json"

            prompt_text = prompt
            if resolved_images and channel != "codex":
                refs = "\n".join(f"- {p}" for p in resolved_images)
                prompt_text = f"{prompt}\n\n[本地待审图路径]\n{refs}"

            use_devnull_stdin = False
            if channel == "codex":
                cmd = [
                    binary,
                    "exec",
                    "--ignore-user-config",
                    "--ephemeral",
                    "--sandbox",
                    "read-only",
                    "--skip-git-repo-check",
                    "-c",
                    "features.shell_tool=false",
                    "-c",
                    "features.multi_agent=false",
                    "-c",
                    'model_reasoning_effort="medium"',
                    "--output-schema",
                    str(schema_file),
                    "--output-last-message",
                    str(output_file),
                    "-",
                ]
                if os.getenv("REPORT_MODEL"):
                    cmd[2:2] = ["--model", os.environ["REPORT_MODEL"]]
                for img_path in resolved_images:
                    cmd[2:2] = ["--image", str(img_path)]
            elif channel == "agy":
                schema_json = json.dumps(schema, ensure_ascii=False)
                large_schema = len(schema_json) > 12000
                agy_prompt = (
                    f"{prompt_text}\n\n请仅返回严格符合以下 JSON Schema 的纯 JSON 对象，不调用任何工具：\n{schema_json}"
                    if large_schema
                    else prompt_text
                )
                safe_prompt = agy_prompt if not agy_prompt.startswith("-") else ("\n" + agy_prompt)
                if len(safe_prompt.encode("utf-8")) > 350_000:
                    prompt_file = tmp_dir / "prompt.txt"
                    prompt_file.write_text(agy_prompt, encoding="utf-8")
                    arg_prompt = f"请读取 {prompt_file} 中的全部材料与要求，严格按 JSON Schema 返回结果，不调用其它工具。"
                else:
                    arg_prompt = safe_prompt
                use_devnull_stdin = True
                cmd = [
                    binary,
                    "--output-format",
                    "json",
                    "--disable-slash-commands",
                    "--sandbox",
                    "--print",
                    arg_prompt,
                ]
                if not large_schema:
                    cmd[1:1] = ["--json-schema", str(schema_file)]
                if os.getenv("AGY_MODEL"):
                    cmd[1:1] = ["--model", os.environ["AGY_MODEL"]]
                if os.getenv("AGY_EFFORT"):
                    cmd[1:1] = ["--effort", os.environ["AGY_EFFORT"]]
                for parent_dir in sorted({str(p.parent) for p in resolved_images} | ({str(tmp_dir)} if len(safe_prompt.encode("utf-8")) > 350_000 else set())):
                    cmd[1:1] = ["--add-dir", parent_dir]
            elif channel == "glm":
                schema_hint = json.dumps(schema, ensure_ascii=False)
                full_prompt = (
                    f"{prompt_text}\n\n请仅返回严格符合以下 JSON Schema 的纯 JSON 对象，不要输出任何额外解释：\n{schema_hint}"
                )
                glm_model = os.getenv("GLM_MODEL", "GLM-5.4").strip() or "GLM-5.4"
                use_devnull_stdin = True
                attach_args: List[str] = []
                if len(full_prompt.encode("utf-8")) > 120_000:
                    prompt_file = tmp_dir / "glm_prompt.txt"
                    prompt_file.write_text(full_prompt, encoding="utf-8")
                    arg_prompt = "请读取附件 glm_prompt.txt 中的全部材料与 JSON Schema 要求，仅返回纯 JSON 对象。"
                    attach_args = ["--attach", str(prompt_file)]
                else:
                    arg_prompt = full_prompt
                cmd = [
                    binary,
                    "-m",
                    glm_model,
                    "-p",
                    arg_prompt,
                    "--mode",
                    "plan",
                    "--disallowed-tools",
                    "Bash,Edit,Write,Read,Glob,Grep,WebSearch,Task",
                    "--cwd",
                    str(tmp_dir),
                    *attach_args,
                ]
                for img_path in resolved_images:
                    cmd.extend(["--attach", str(img_path)])
            elif channel == "gemini":
                schema_hint = json.dumps(schema, ensure_ascii=False)
                prompt_text = (
                    f"{prompt_text}\n\n请仅返回严格符合以下 JSON Schema 的纯 JSON 对象，不要输出多余说明：\n{schema_hint}"
                )
                cmd = [
                    binary,
                    "-p",
                    "请严格按 stdin 提供的材料与 JSON Schema 输出合法 JSON。",
                    "-o",
                    "json",
                    "--approval-mode",
                    "plan",
                ]
                if os.getenv("GEMINI_MODEL"):
                    cmd.extend(["-m", os.environ["GEMINI_MODEL"]])
                for parent_dir in sorted({str(p.parent) for p in resolved_images}):
                    cmd.extend(["--include-directories", parent_dir])
            else:
                schema_hint = json.dumps(schema, ensure_ascii=False)
                prompt_text = (
                    f"{prompt_text}\n\n请仅返回严格符合以下 JSON Schema 的纯 JSON 对象：\n{schema_hint}"
                )
                cmd = [binary, "-p", "--output-format", "json", "--permission-mode", "plan"]
                if os.getenv("CLAUDE_MODEL"):
                    cmd.extend(["--model", os.environ["CLAUDE_MODEL"]])

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(tmp_dir),
                env=env,
                start_new_session=True,
                stdin=asyncio.subprocess.DEVNULL if use_devnull_stdin else asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(None if use_devnull_stdin else prompt_text.encode("utf-8")),
                    timeout=timeout,
                )
            except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await proc.wait()
                raise TimeoutError(f"订阅通道 {channel} 执行超时或被取消") from exc

            if proc.returncode != 0:
                err_tail = stderr_b.decode("utf-8", errors="ignore")[-300:]
                raise RuntimeError(f"订阅通道 {channel} 返回非零状态 ({proc.returncode}): {err_tail}")

            if channel == "codex":
                if not output_file.is_file():
                    raise RuntimeError("Codex 未写入结果文件")
                return model_cls.model_validate_json(output_file.read_text(encoding="utf-8"))

            raw_stdout = stdout_b.decode("utf-8", errors="ignore")
            return extract_json_payload(raw_stdout, model_cls)


async def invoke_structured_subscription(
    prompt: str,
    model_cls: Type[BaseModel],
    *,
    role: str = "reasoning",
    provider: str = "auto",
    timeout: float = 300,
    images: Optional[Sequence[Any]] = None,
    schema_fn: Optional[Callable[[Type[BaseModel]], Dict[str, Any]]] = None,
    pool: Optional[SubscriptionChannelPool] = None,
) -> BaseModel:
    """Invoke a local logged-in subscription CLI with auto-fallback on transient hangs/errors."""
    resolved_images: List[Path] = []
    for img in images or []:
        img_path = Path(img).expanduser().resolve()
        if not img_path.is_file():
            raise ValueError("图文复核所需图片不存在，未调用模型。")
        resolved_images.append(img_path)

    detected = detect_subscription_channels()
    candidates = _resolve_candidate_channels(role, provider, detected)
    channels = detected.get("channels") if isinstance(detected.get("channels"), dict) else detected
    schema = (schema_fn or _strict_schema)(model_cls)
    active_pool = pool or CHANNEL_POOL
    env = {k: v for k, v in os.environ.items() if k in ALLOWED_ENV_KEYS}

    loop = asyncio.get_running_loop()
    deadline = loop.time() + float(timeout)
    last_exc: Optional[Exception] = None
    for idx, channel in enumerate(candidates):
        binary = (channels.get(channel) or {}).get("binary") or ""
        if not binary:
            continue
        remaining = deadline - loop.time()
        if remaining <= 1.0:
            break
        is_last = idx == len(candidates) - 1
        attempt_timeout = remaining if is_last else min(45.0, max(15.0, remaining * 0.4))
        try:
            return await _run_channel_once(
                channel,
                binary,
                prompt,
                model_cls,
                timeout=attempt_timeout,
                resolved_images=resolved_images,
                schema=schema,
                env=env,
                active_pool=active_pool,
            )
        except (TimeoutError, RuntimeError, ValueError) as exc:
            last_exc = exc
            if is_last:
                raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"角色 {role} 没有可用的订阅 CLI 通道")
