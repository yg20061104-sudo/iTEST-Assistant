import json
import random
import time

import requests
from loguru import logger

from .errors import PlanError, response_error, retry_after_seconds, service_error
from .oauth import AccountManager, RESOURCE


class ChatGPTPlanClient:
    MAX_RETRIES = 2
    MAX_RETRY_WAIT = 60

    def __init__(self, profile_id, model=None, manager=None):
        self.profile_id = profile_id
        self.model = model
        self.manager = manager or AccountManager()

    def list_models(self):
        token = self.manager.access_token(self.profile_id)
        data = self.manager._json("GET", RESOURCE + "/models", headers={"Authorization": "Bearer " + token})
        models = [{"slug": m["slug"], "display_name": m.get("display_name") or m["slug"]}
                  for m in data.get("models", []) if m.get("visibility") == "list" and m.get("slug")]
        if not models:
            raise PlanError("账号没有返回可供本应用选择的模型；请检查套餐授权或工作区权限。", "no_models")
        return models

    def generate(self, instructions, question, cancel=None):
        if not self.model:
            raise PlanError("请先选择该账号可用的模型。", "model_required")
        payload = {
            "model": self.model, "instructions": instructions,
            "input": [{"role": "user", "content": question}], "store": False, "stream": True,
        }
        waited = 0
        for attempt in range(self.MAX_RETRIES + 1):
            if cancel is not None and cancel.is_set():
                raise PlanError("已停止 ChatGPT 请求。", "cancelled")
            stream_started = False
            try:
                token = self.manager.access_token(self.profile_id)
                with self.manager.session.post(RESOURCE + "/responses", json=payload,
                        headers={"Authorization": "Bearer " + token, "Accept": "text/event-stream"},
                        stream=True, timeout=(15, 180)) as response:
                    if not response.ok:
                        raise response_error(response)
                    stream_started = True
                    return read_response_stream(response.iter_lines(), cancel=cancel)
            except requests.RequestException as exc:
                # After streaming starts, delivery is ambiguous: do not replay it.
                failure = PlanError("ChatGPT 连接中断或超时，本次生成未完成，可重试。", "network_error",
                                    retryable=not stream_started and isinstance(exc, (requests.ConnectionError, requests.Timeout)))
            except PlanError as exc:
                failure = exc
                if stream_started and failure.retryable:
                    failure.retry_after = retry_after_seconds(response.headers.get("Retry-After"))
            if not failure.retryable or attempt >= self.MAX_RETRIES:
                raise failure from None
            delay = max(2 ** (attempt + 1) + random.uniform(0, 0.5), failure.retry_after or 0)
            if waited + delay > self.MAX_RETRY_WAIT:
                # A server hint is a minimum; never shorten it to our budget.
                raise failure from None
            logger.warning(f"ChatGPT 暂时失败（{failure.code}），{delay:.1f} 秒后自动重试 {attempt + 1}/{self.MAX_RETRIES}；仅重试当前请求")
            if cancel is not None:
                if cancel.wait(delay):
                    raise PlanError("已停止 ChatGPT 请求。", "cancelled")
            else:
                time.sleep(delay)
            waited += delay


def read_response_stream(lines, cancel=None):
    """Only response.completed is a success; partial text is never returned."""
    chunks, data_lines = [], []
    completed_text = None
    completed = False
    received_output = False

    def consume(data):
        nonlocal completed, completed_text, received_output
        if not data or data == "[DONE]":
            return
        try:
            event = json.loads(data)
        except ValueError:
            raise PlanError("ChatGPT 流式响应格式错误，未采用部分输出。", "invalid_stream") from None
        kind = event.get("type", "")
        if kind == "response.completed" or kind.startswith(("response.output_", "response.content_part.", "response.reasoning", "response.refusal.")):
            received_output = True
        if kind == "response.output_text.delta":
            chunks.append(event.get("delta", ""))
        elif kind == "response.completed":
            response = event.get("response", {})
            if response.get("status", "completed") != "completed":
                raise PlanError("ChatGPT 响应未完成。", "incomplete_response")
            completed = True
            texts = [c.get("text", "") for item in response.get("output", [])
                     if item.get("type") == "message" for c in item.get("content", [])
                     if c.get("type") == "output_text"]
            if texts:
                completed_text = "".join(texts)
        elif kind in {"response.failed", "error"}:
            error = event.get("response", {}).get("error") or event.get("error") or event
            failure = service_error(str(error.get("code", "response_failed")))
            if received_output:
                failure.retryable = False
            raise failure
        elif kind == "response.incomplete":
            raise PlanError("ChatGPT 输出未完整结束，请减少单次题量后重试。", "incomplete_response")
        elif kind == "response.refusal.delta":
            raise PlanError("模型没有返回本次请求的答案。", "refusal")

    for line in lines:
        if cancel is not None and cancel.is_set():
            raise PlanError("已停止 ChatGPT 请求。", "cancelled")
        if isinstance(line, bytes):
            line = line.decode("utf-8")
        if not line:
            if data_lines:
                consume("\n".join(data_lines))
                data_lines = []
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        consume("\n".join(data_lines))
    if not completed:
        raise PlanError("连接结束但没有收到完成确认，未采用本次部分输出。", "interrupted_stream")
    text = completed_text if completed_text is not None else "".join(chunks)
    if not text.strip():
        raise PlanError("模型完成了请求，但没有返回可用文本。", "empty_output")
    return text
