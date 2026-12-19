"""OpenAI-compatible chat client used by the semantic LLM engine.

The client intentionally depends only on the standard library so the frozen
desktop builds do not need extra packages. Configuration precedence is:
explicit arguments > environment variables > saved settings > defaults.
"""
from __future__ import annotations

import base64
import io
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"
DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEEPSEEK_MODELS = ("deepseek-chat", "deepseek-flash", "deepseek-reasoner")
DEFAULT_TIMEOUT = 180
DEFAULT_MAX_TOKENS = 8192

ENV_BASE_URL = "PDF2TEX_LLM_BASE_URL"
ENV_API_KEY = "PDF2TEX_LLM_API_KEY"
ENV_MODEL = "PDF2TEX_LLM_MODEL"
ENV_TIMEOUT = "PDF2TEX_LLM_TIMEOUT"


class LLMError(RuntimeError):
    """Raised when the configured chat service cannot be reached or parsed."""


@dataclass
class LLMConfig:
    base_url: str = DEFAULT_BASE_URL
    api_key: str = ""
    model: str = DEFAULT_MODEL
    timeout: int = DEFAULT_TIMEOUT
    max_tokens: int = DEFAULT_MAX_TOKENS
    temperature: float = 0.0
    enable_thinking: bool = False
    max_image_side: int = 1600
    image_quality: int = 85

    def endpoint(self) -> str:
        base = self.base_url.strip().rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def is_deepseek_official(self) -> bool:
        host = (urllib.parse.urlparse(self.base_url.strip()).hostname or "").lower()
        return host == "api.deepseek.com" or host.endswith(".deepseek.com")

    def validate(self) -> None:
        if not self.base_url.strip():
            raise LLMError("未配置 LLM Base URL，可通过 --llm-base-url 或环境变量 PDF2TEX_LLM_BASE_URL 设置。")
        if not self.api_key.strip():
            raise LLMError("未配置 LLM API Key，可通过 --llm-api-key 或环境变量 PDF2TEX_LLM_API_KEY 设置。")
        if not self.model.strip():
            raise LLMError("未配置 LLM 模型，可通过 --llm-model 或环境变量 PDF2TEX_LLM_MODEL 设置。")


def _saved_settings() -> dict:
    try:
        from .settings import load

        return load()
    except Exception:
        return {}


def resolve_config(base_url: str | None = None, api_key: str | None = None,
                   model: str | None = None, timeout: int | None = None,
                   settings: dict | None = None) -> LLMConfig:
    """Resolve LLM settings from flags, environment variables and saved preferences."""
    saved = settings if settings is not None else _saved_settings()
    resolved_base = (
        base_url
        or os.environ.get(ENV_BASE_URL)
        or saved.get("llm_base_url")
        or DEFAULT_BASE_URL
    )
    resolved_key = (
        api_key
        or os.environ.get(ENV_API_KEY)
        or saved.get("llm_api_key")
        or ""
    )
    resolved_model = (
        model
        or os.environ.get(ENV_MODEL)
        or saved.get("llm_model")
        or DEFAULT_MODEL
    )
    resolved_timeout = timeout
    if resolved_timeout is None:
        raw = os.environ.get(ENV_TIMEOUT)
        if raw:
            try:
                resolved_timeout = int(raw)
            except ValueError:
                resolved_timeout = None
        if resolved_timeout is None:
            try:
                resolved_timeout = int(saved.get("llm_timeout") or DEFAULT_TIMEOUT)
            except (TypeError, ValueError):
                resolved_timeout = DEFAULT_TIMEOUT
    return LLMConfig(
        base_url=str(resolved_base).strip(),
        api_key=str(resolved_key).strip(),
        model=str(resolved_model).strip(),
        timeout=max(10, int(resolved_timeout)),
    )


def encode_image(image, max_side: int = 1600, quality: int = 85) -> str:
    """Encode a PIL image as a JPEG data URI, downscaling to keep tokens bounded."""
    from PIL import Image

    image = image.convert("RGB")
    if max(image.size) > max_side:
        ratio = max_side / max(image.size)
        image = image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


LATEX_COMMANDS = {
    "frac", "dfrac", "tfrac", "sqrt", "text", "textrm", "textbf", "textit", "mathrm",
    "mathbf", "mathit", "mathbb", "mathcal", "mathfrak", "mathsf", "operatorname",
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta",
    "vartheta", "iota", "kappa", "lambda", "mu", "nu", "xi", "pi", "varpi", "rho",
    "varrho", "sigma", "varsigma", "tau", "upsilon", "phi", "varphi", "chi", "psi", "omega",
    "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon", "Phi", "Psi", "Omega",
    "times", "cdot", "div", "pm", "mp", "ast", "star", "circ", "bullet", "oplus", "otimes",
    "le", "leq", "ge", "geq", "ne", "neq", "approx", "sim", "simeq", "cong", "equiv",
    "propto", "ll", "gg", "infty", "partial", "nabla", "hbar", "ell", "prime",
    "sum", "prod", "int", "oint", "lim", "sin", "cos", "tan", "cot", "sec", "csc",
    "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "log", "ln", "lg", "exp", "max", "min",
    "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr",
    "begin", "end", "quad", "qquad", "space", "hspace", "vspace", "phantom", "mbox", "hbox",
    "overline", "underline", "widehat", "widetilde", "vec", "hat", "bar", "tilde", "dot", "ddot",
    "overrightarrow", "overleftarrow", "overset", "underset", "stackrel", "boxed",
    "angle", "perp", "parallel", "triangle", "triangleleft", "triangleright", "square",
    "because", "therefore", "uparrow", "downarrow", "rightarrow", "leftarrow",
    "Rightarrow", "Leftarrow", "leftrightarrow", "Leftrightarrow", "to", "mapsto",
    "in", "notin", "subset", "supset", "subseteq", "supseteq", "cup", "cap", "emptyset", "varnothing",
    "forall", "exists", "neg", "land", "lor", "implies", "iff", "ldots", "cdots", "dots", "vdots", "ddots",
    "lfloor", "rfloor", "lceil", "rceil", "langle", "rangle", "lbrace", "rbrace", "mid", "vert", "Vert",
    "rm", "bf", "it", "sf", "tt", "displaystyle", "textstyle", "scriptstyle", "limits", "nolimits",
    "binom", "choose", "atop", "cases", "matrix", "pmatrix", "bmatrix", "vmatrix", "array",
    "aligned", "align", "gather", "split", "equation", "label", "tag", "nonumber", "notag",
    "color", "textcolor", "binom", "substack", "not", "ne", "overline", "textcircled",
}


def _repair_latex_backslashes(raw: str) -> str:
    """Double single LaTeX backslashes inside model JSON before json.loads.

    Some models emit raw ``\\frac`` or ``\\text`` commands; ``\\t`` would
    otherwise silently become a tab character and ``\\c`` would fail parsing.
    """
    out: list[str] = []
    index = 0
    length = len(raw)
    while index < length:
        char = raw[index]
        if char != "\\":
            out.append(char)
            index += 1
            continue
        if index + 1 >= length:
            out.append(char)
            index += 1
            continue
        nxt = raw[index + 1]
        if nxt == "\\":
            out.append("\\\\")
            index += 2
            continue
        end = index + 1
        while end < length and raw[end].isalpha():
            end += 1
        word = raw[index + 1:end]
        if word and word in LATEX_COMMANDS:
            out.append("\\\\" + word)
            index = end
            continue
        if nxt in '"\\/bfnrtu':
            out.append("\\" + nxt)
            index += 2
            continue
        out.append("\\\\" + nxt)
        index += 2
    return "".join(out)


def extract_json(text: str) -> Any:
    """Parse a JSON object from a model reply, tolerating markdown fences."""
    content = (text or "").strip()
    if content.startswith("```"):
        content = content.strip("`")
        if content.lower().startswith("json"):
            content = content[4:]
        content = content.strip()
    candidates = [content]
    start = content.find("{")
    end = content.rfind("}")
    if start != -1 and end > start:
        candidates.append(content[start:end + 1])
    last_error: ValueError | None = None
    for candidate in candidates:
        for variant in (_repair_latex_backslashes(candidate), candidate):
            try:
                return json.loads(variant)
            except ValueError as error:
                last_error = error
    raise last_error or ValueError("无法解析 JSON")


def _has_image_parts(messages: list[dict]) -> bool:
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    return True
    return False


def _strip_image_parts(messages: list[dict]) -> list[dict]:
    """Convert multimodal message lists into plain text for text-only providers."""
    stripped: list[dict] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            texts = [
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            copied = dict(message)
            copied["content"] = "\n".join(text for text in texts if text)
            stripped.append(copied)
        else:
            stripped.append(dict(message))
    return stripped


class LLMClient:
    """Minimal chat-completions client with usage tracking and retries."""

    def __init__(self, config: LLMConfig):
        config.validate()
        self.config = config
        self.vision_supported = True
        self.usage = {
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "seconds": 0.0,
        }

    def _post(self, payload: dict) -> dict:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.config.endpoint(),
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.api_key}",
                "Accept": "application/json",
                "User-Agent": "pdf2tex/0.4.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.config.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def chat(self, messages: list[dict], *, max_tokens: int | None = None,
             temperature: float | None = None, json_mode: bool = False) -> str:
        is_deepseek = self.config.is_deepseek_official()
        is_reasoner = self.config.model.strip().lower().startswith("deepseek-reasoner")
        effective_messages = (
            _strip_image_parts(messages)
            if (not self.vision_supported and _has_image_parts(messages))
            else messages
        )
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": effective_messages,
            "max_tokens": max_tokens or self.config.max_tokens,
        }
        if not is_reasoner:
            payload["temperature"] = self.config.temperature if temperature is None else temperature
        if not self.config.enable_thinking:
            if is_deepseek and not is_reasoner:
                payload["thinking"] = {"type": "disabled"}
            elif not is_deepseek:
                payload["chat_template_kwargs"] = {"enable_thinking": False}
        if json_mode and not is_reasoner:
            payload["response_format"] = {"type": "json_object"}

        attempts = 5
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                started = time.time()
                data = self._post(payload)
                elapsed = time.time() - started
                self._record_usage(data.get("usage") or {}, elapsed)
                choices = data.get("choices") or []
                if not choices:
                    raise LLMError("LLM 返回为空（缺少 choices）")
                choice = choices[0]
                message = choice.get("message") or {}
                content = message.get("content")
                if not content:
                    finish_reason = choice.get("finish_reason")
                    reasoning = (message.get("reasoning_content") or message.get("reasoning") or "").strip()
                    last_error = LLMError(
                        f"LLM 未返回正文（finish_reason={finish_reason}，"
                        f"reasoning={reasoning[:120]!r}）"
                    )
                    # Thinking/reasoning models can spend all max_tokens before emitting content.
                    if finish_reason == "length" and payload["max_tokens"] < 32768 and attempt + 1 < attempts:
                        payload["max_tokens"] = min(32768, max(16384, payload["max_tokens"] * 2))
                        continue
                    raise last_error
                return content
            except urllib.error.HTTPError as error:
                body = ""
                try:
                    body = error.read().decode("utf-8", errors="replace")
                except Exception:
                    pass
                last_error = LLMError(f"LLM 请求失败 HTTP {error.code}：{body[:300]}")
                # Some OpenAI-compatible providers reject optional parameters or image parts.
                if error.code in (400, 422):
                    if "thinking" in payload:
                        payload.pop("thinking", None)
                        continue
                    if "chat_template_kwargs" in payload:
                        payload.pop("chat_template_kwargs", None)
                        continue
                    if _has_image_parts(payload["messages"]):
                        payload["messages"] = _strip_image_parts(payload["messages"])
                        self.vision_supported = False
                        continue
                    if "response_format" in payload:
                        payload.pop("response_format", None)
                        continue
                    if "temperature" in payload:
                        payload.pop("temperature", None)
                        continue
                    if payload.get("max_tokens", 0) > DEFAULT_MAX_TOKENS:
                        payload["max_tokens"] = DEFAULT_MAX_TOKENS
                        continue
                if error.code not in (408, 409, 429, 500, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
                last_error = LLMError(f"LLM 请求失败：{error}")
            if attempt + 1 < attempts:
                time.sleep(1.5 * (attempt + 1))
        raise last_error or LLMError("LLM 请求失败")

    def chat_json(self, messages: list[dict], *, max_tokens: int | None = None) -> Any:
        content = self.chat(messages, max_tokens=max_tokens, json_mode=True)
        try:
            return extract_json(content)
        except ValueError as error:
            raise LLMError(f"LLM 返回的不是合法 JSON：{error}") from error

    def test_connection(self) -> dict:
        """Verify endpoint, key, model, and whether multimodal image input is supported."""
        from PIL import Image

        started = time.time()
        probe_image = Image.new("RGB", (32, 32), (255, 255, 255))
        data_uri = encode_image(probe_image, max_side=32, quality=80)
        messages = [
            {"role": "system", "content": '只输出 JSON 对象 {"ok": true}，不要输出任何其他内容。'},
            {"role": "user", "content": [
                {"type": "text", "text": '请返回 JSON：{"ok": true}'},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ]},
        ]
        result = self.chat_json(messages, max_tokens=512)
        if not isinstance(result, dict):
            raise LLMError("模型返回了非 JSON 对象")
        return {
            "ok": True,
            "vision": self.vision_supported,
            "model": self.config.model,
            "seconds": round(time.time() - started, 2),
        }

    def _record_usage(self, usage: dict, elapsed: float) -> None:
        self.usage["calls"] += 1
        self.usage["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        self.usage["completion_tokens"] += int(usage.get("completion_tokens") or 0)
        self.usage["total_tokens"] += int(usage.get("total_tokens") or 0)
        self.usage["seconds"] = round(self.usage["seconds"] + elapsed, 2)
