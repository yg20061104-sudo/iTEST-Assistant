"""Parse iTEST's mixed audio URL / playback-marker lists before downloading."""

import json
import re
from urllib.parse import urljoin, urlparse

import requests


class AudioResourceError(ValueError):
    pass


def parse_audio_resources(raw_lists, page_url):
    resources = []
    has_entries = False

    def visit(value):
        nonlocal has_entries
        if value is None or value == "":
            return
        has_entries = True
        if isinstance(value, bool):
            raise AudioResourceError("听力资源列表包含无法识别的标记。")
        if isinstance(value, (int, float)):
            return  # Playback counts/durations are not URLs.
        if isinstance(value, list):
            for item in value:
                visit(item)
            return
        if isinstance(value, dict):
            fields = [key for key in ("url", "src", "path") if key in value]
            if len(fields) == 1:
                visit(value[fields[0]])
                return
            if value and all(str(key).isdigit() for key in value):
                for item in value.values():
                    visit(item)
                return
            raise AudioResourceError("听力资源对象格式无法识别，已停止下载。")
        if not isinstance(value, str):
            raise AudioResourceError("听力资源列表格式无法识别。")
        value = value.strip()
        if not value or re.fullmatch(r"\d+(?:\.\d+)?", value):
            return
        parsed = urlparse(value)
        if not parsed.scheme and not parsed.netloc:
            # Only a file path is a valid relative resource, never bare IDs such as '2'.
            if not re.search(r"\.(mp3|wav|m4a|aac|ogg|flac|wma)$", parsed.path, re.I):
                raise AudioResourceError("发现无法识别的听力资源地址，已停止下载。")
        url = urljoin(page_url, value)
        resolved = urlparse(url)
        if resolved.scheme not in {"https", "http"} or not resolved.hostname or resolved.username:
            raise AudioResourceError("听力资源地址格式不受支持。")
        resources.append(url)

    for raw in raw_lists:
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            raise AudioResourceError("听力资源列表不是有效的 JSON。") from None
        if not isinstance(value, (list, dict)):
            raise AudioResourceError("听力资源列表格式无法识别。")
        if value:
            visit(value)
    if has_entries and not resources:
        raise AudioResourceError("页面存在听力资源列表，但未解析出音频地址，已停止作答。")
    return resources


def fetch_audio(http, url, headers, check_cancelled, wait):
    """No browser refresh/cookie injection; retry only transient download failures."""
    for attempt in range(3):
        check_cancelled()
        try:
            with http.get(url, headers=headers, timeout=(15, 45)) as response:
                status = response.status_code
                if status in {429, 502, 503, 504} and attempt < 2:
                    wait(0.5 * (attempt + 1))
                    continue
                if status != 200:
                    raise AudioResourceError(f"音频请求返回 HTTP {status}，请检查资源访问状态。")
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                content = response.content
                if content_type.startswith("text/") or content_type in {"application/json", "application/xhtml+xml"}:
                    raise AudioResourceError("资源返回了网页或错误信息，可能需要重新登录。")
                if not content or content.lstrip().lower().startswith((b"<!doctype html", b"<html", b"{\"")):
                    raise AudioResourceError("资源未返回有效音频内容，已停止作答。")
                check_cancelled()
                return content
        except requests.RequestException:
            if attempt == 2:
                raise AudioResourceError("音频请求连接中断或超时，请检查网络和代理。") from None
            wait(0.5 * (attempt + 1))
