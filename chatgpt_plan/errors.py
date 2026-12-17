from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math


class PlanError(RuntimeError):
    """User-readable failure; never include bearer tokens or raw HTTP bodies."""

    def __init__(self, message, code="request_failed", *, retryable=False, retry_after=None):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after


def retry_after_seconds(value):
    if not isinstance(value, str):
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            deadline = parsedate_to_datetime(value)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            seconds = (deadline - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) and seconds >= 0 else None


def response_error(response):
    try:
        body = response.json()
        error = body.get("error", {})
        code = error.get("code") or error.get("type") if isinstance(error, dict) else error
    except (ValueError, AttributeError):
        code = None
    error = service_error(str(code or "http_" + str(response.status_code)), response.status_code)
    error.retry_after = retry_after_seconds(getattr(response, "headers", {}).get("Retry-After"))
    return error


def service_error(code, status=None):
    if code in {"subscription_sharing_usage_limit_exceeded", "insufficient_quota",
                "organization_usage_limit_exceeded", "organization_spend_limit_exceeded",
                "project_spend_limit_exceeded", "billing_hard_limit_reached"}:
        return PlanError("ChatGPT 账号额度或用量限制已达上限，请在使用情况中检查；自动重试无法恢复额度。", code)
    if code == "subscription_sharing_usage_unavailable":
        return PlanError("当前账号或工作区暂不能为此应用提供 ChatGPT 额度。", code)
    if code in {"invalid_grant", "invalid_token"} or status == 401:
        return PlanError("ChatGPT 授权已失效，请重新登录该账号。", code)
    if status == 403:
        return PlanError("该账号尚未获准使用所选模型或套餐额度，请检查授权和工作区权限。", code)
    # Codes can be controlled by a remote response; keep diagnostics bounded.
    safe = code if code.replace("_", "").replace("-", "").isalnum() and len(code) < 90 else "request_failed"
    if safe in {"server_is_overloaded", "server_error", "service_unavailable_error"} or status in {500, 502, 503, 504}:
        return PlanError("ChatGPT 模型服务暂时过载或不可用，当前题组未生成完整答案；请稍后重试。", safe, retryable=True)
    if safe in {"rate_limit_exceeded", "slow_down", "http_429"}:
        return PlanError("ChatGPT 请求暂时受到速率限制，当前题组未完成，请稍后重试。", safe, retryable=True)
    if status == 429:
        return PlanError("ChatGPT 账号额度或速率受限，请在使用情况中检查后重试。", safe)
    return PlanError(f"ChatGPT 请求未完成（{safe}）；没有将本次输出记为成功。", safe)
