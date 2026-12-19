"""Optional text-only adapter for Chat Completions compatible services."""
from collections.abc import Collection

import httpx

from .client import Message
from .errors import ChatError


class AIResponder:
    """Callable for Client.run_bot. Keeps a bounded context for each allowed sender."""

    def __init__(self, *, base_url: str, model: str, allowed_users: Collection[str],
                 api_key: str | None = None, history_turns: int = 6,
                 system_prompt: str = "你是银河聊天助手，请简洁准确地回答问题。",
                 timeout: float = 60):
        if isinstance(allowed_users, str) or not allowed_users:
            raise ValueError("请用列表或集合指定允许访问 AI 的用户名")
        if not model or not base_url or history_turns < 0:
            raise ValueError("请检查模型、服务地址和历史轮数")
        self.allowed_users = frozenset(allowed_users)
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._model = model
        self._headers = {"Authorization": "Bearer " + api_key} if api_key else {}
        self._timeout = timeout
        self._system = system_prompt
        self._turns = history_turns
        self._history: dict[str, list[dict[str, str]]] = {}

    def __call__(self, msg: Message) -> str | None:
        if msg.sender not in self.allowed_users or msg.type != "text" or msg.automated:
            return None
        parts = msg.text.strip().split(maxsplit=1)
        if not parts or parts[0] != "/ai":
            return None
        if len(parts) == 1:
            return "输入 /ai 问题 来提问，输入 /ai reset 清空本人的对话记录。"
        if parts[1] == "reset":
            self._history.pop(msg.sender, None)
            return "已清空本人的对话记录。"

        turns = [*self._history.get(msg.sender, []), {"role": "user", "content": parts[1]}]
        payload = {"model": self._model, "messages": [
            {"role": "system", "content": self._system}, *turns
        ]}
        try:
            response = httpx.post(self._url, json=payload, headers=self._headers,
                                  timeout=self._timeout, trust_env=False)
            response.raise_for_status()
            answer = response.json()["choices"][0]["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError
        except httpx.HTTPStatusError as exc:
            raise ChatError(f"模型服务返回 HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise ChatError("模型服务连接失败或超时") from exc
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ChatError("模型未返回有效的文本回答") from exc
        if self._turns:
            turns.append({"role": "assistant", "content": answer})
            self._history[msg.sender] = turns[-2 * self._turns:]
        return answer
