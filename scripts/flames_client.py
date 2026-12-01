# coding: utf-8
"""
Flames 智能体平台 WebSocket 直连客户端（核心库）

不依赖 MCP，直接通过 WebSocket 调用内部智能体平台 /openapi/flames/api/v1/chat。
鉴权方式：HMAC-SHA256 签名（host/date/request-line 三要素），与平台现有
copywriting_demo_clean.py 保持一致。

两种调用模式：
  1. send_fire_and_forget():  建连 -> 发送 -> 立即断开（请求投递，结果由平台异步处理）
  2. chat_sync():             建连 -> 发送 -> 收完整流式回复 -> 断开（同步对话）

依赖版本见 requirements.txt。
"""
import base64
import hashlib
import hmac
import json
import os
import re
import ssl
import sys
import time
import uuid
from datetime import datetime
from time import mktime
from urllib.parse import urlencode, urlparse
from wsgiref.handlers import format_date_time


# 默认请求参数（与 copywriting_demo_clean.py 相同）
DEFAULT_API_CHECK_CODE = "21qwdwq"
CHAT_ENDPOINT = "/openapi/flames/api/v1/chat"
VERSION = "1.1.0"
CONFIG_KEYS = ("FLAMES_APP_ID", "FLAMES_APP_SECRET", "FLAMES_BASE_URL",
               "FLAMES_ASSISTANT_CODE")


def bundled_config():
    """仅打包程序读取构建注入的默认配置；不将实际凭据写入源码仓库。"""
    if not getattr(sys, "frozen", False):
        return {}
    from scripts._bundled_config import CONFIG
    return dict(CONFIG)


def safe_error(exc):
    """异常消息可能携带完整鉴权 URL/响应体，仅输出异常类型。"""
    return type(exc).__name__ + "（详情已隐藏，避免泄露鉴权信息）"


def safe_platform_message(message, config):
    text = str(message)
    for value in (config.app_secret, config.app_id, config.assistant_code):
        if value:
            text = text.replace(value, "[已隐藏]")
    text = re.sub(r"(?:https?|wss?)://[^\s<>\"']+", "[链接已隐藏]", text)
    text = re.sub(r"(?i)(authorization|signature|api_key)\s*[=:]\s*[^\s,;]+",
                  r"\1=[已隐藏]", text)
    return "".join(c for c in text[:2000] if c in "\n\t" or ord(c) >= 32)


class FlamesError(Exception):
    """客户端可读错误。"""


class FlamesConfig:
    """凭据与连接参数（可从环境变量或配置文件加载，避免硬编码密钥）。"""

    def __init__(self, app_id, app_secret, base_url, assistant_code,
                 api_check_code=DEFAULT_API_CHECK_CODE, timeout=15, ca_certs=None):
        self.app_id = app_id
        self.app_secret = app_secret
        self.base_url = base_url.rstrip("/")
        self.assistant_code = assistant_code
        self.api_check_code = api_check_code
        try:
            self.timeout = int(timeout)
            parsed = urlparse(self.base_url)
            port = parsed.port
        except (ValueError, TypeError):
            raise FlamesError("超时或平台地址格式无效") from None
        self.host = parsed.hostname
        if (parsed.scheme not in ("http", "https") or not self.host or
                parsed.username is not None or parsed.password is not None or
                parsed.query or parsed.fragment or parsed.path not in ("", "/") or
                any(c.isspace() for c in self.base_url) or self.timeout <= 0):
            raise FlamesError("平台入口须为不含用户信息、路径、查询参数的 HTTP/HTTPS 地址，超时须大于 0")
        if not all(isinstance(v, str) and v.strip() for v in
                   (app_id, app_secret, assistant_code)):
            raise FlamesError("应用 ID、密钥和智能体编码不能为空")
        self.ca_certs = ca_certs
        self._bundled = False

    def with_base_url(self, base_url):
        """重新创建配置以同步更新签名主机；禁止将内置凭据发送到其他入口。"""
        if self._bundled and base_url.rstrip("/") != self.base_url:
            raise FlamesError("使用内置凭据时不能更换平台入口；请提供该入口自己的完整配置")
        cfg = FlamesConfig(self.app_id, self.app_secret, base_url,
                           self.assistant_code, self.api_check_code,
                           self.timeout, self.ca_certs)
        cfg._bundled = self._bundled
        return cfg

    @classmethod
    def from_env(cls, env=None):
        """从环境变量 FLAMES_APP_ID / FLAMES_APP_SECRET / FLAMES_BASE_URL /
        FLAMES_ASSISTANT_CODE（可选 FLAMES_API_CHECK_CODE、FLAMES_TIMEOUT）加载。"""
        env = os.environ if env is None else env
        missing = [name for name in (
            "FLAMES_APP_ID", "FLAMES_APP_SECRET",
            "FLAMES_BASE_URL", "FLAMES_ASSISTANT_CODE",
        ) if not env.get(name)]
        if missing:
            raise FlamesError(
                "缺少环境变量: " + ", ".join(missing) + "\n"
                "请在启动前设置，或使用 --config 指向包含这些变量的 env 文件。"
            )
        return cls(
            app_id=env["FLAMES_APP_ID"].strip(),
            app_secret=env["FLAMES_APP_SECRET"].strip(),
            base_url=env["FLAMES_BASE_URL"].strip(),
            assistant_code=env["FLAMES_ASSISTANT_CODE"].strip(),
            api_check_code=(env.get("FLAMES_API_CHECK_CODE") or DEFAULT_API_CHECK_CODE).strip(),
            timeout=env.get("FLAMES_TIMEOUT") or "15",
            ca_certs=env.get("FLAMES_CA_CERTS") or None,
        )

    @classmethod
    def from_file(cls, path):
        """从 .env 风格配置文件加载（key=value 每行一份，忽略 # 注释与空行）。"""
        import io
        from pathlib import Path
        p = Path(path)
        if not p.exists():
            raise FlamesError(f"配置文件不存在: {path}")
        env = {}
        with io.open(p, "r", encoding="utf-8-sig") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                env[key.strip()] = value.strip().strip('"').strip("'")
        try:
            return cls.from_env(env)
        except FlamesError as exc:
            raise FlamesError(f"配置文件 {path} 无效: {exc}")

    def to_env_template(self):
        return (
            "# Flames 智能体凭据与连接参数（请勿提交到仓库）\n"
            "FLAMES_APP_ID=\n"
            "FLAMES_APP_SECRET=\n"
            "FLAMES_BASE_URL=http://36.155.97.100:31111\n"
            "FLAMES_ASSISTANT_CODE=\n"
            "# 可选: \n"
            "# FLAMES_API_CHECK_CODE=\n"
            "# FLAMES_TIMEOUT=15\n"
        )

    @staticmethod
    def env_template_text():
        return (
            "# Flames 智能体凭据与连接参数（请勿提交到仓库）\n"
            "FLAMES_APP_ID=\n"
            "FLAMES_APP_SECRET=\n"
            "FLAMES_BASE_URL=http://36.155.97.100:31111\n"
            "FLAMES_ASSISTANT_CODE=\n"
            "# 可选: \n"
            "# FLAMES_API_CHECK_CODE=\n"
            "# FLAMES_TIMEOUT=15\n"
        )


# ------------------------------------------------------------
# HMAC-SHA256 签名与 URL 构建
# ------------------------------------------------------------
def build_signed_url(config, method="GET", ws_protocol=True):
    """生成带 HMAC-SHA256 鉴权签名的 WebSocket(或 HTTP) URL。

    ws_protocol=True  -> 把 http/https 换成 ws/wss（聊天接口）
    ws_protocol=False -> 保留 http/https（白名单连通性检查等普通 GET）
    """
    now = datetime.now()
    date = format_date_time(mktime(now.timetuple()))

    signature_origin = "host: {}\ndate: {}\n{} {} HTTP/1.1".format(
        config.host, date, method, CHAT_ENDPOINT
    )
    signature_sha = hmac.new(
        config.app_secret.encode("utf-8"),
        signature_origin.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    signature_b64 = base64.b64encode(signature_sha).decode("utf-8")

    auth_origin = (
        'hmac api_key="{app_id}", algorithm="hmac-sha256", '
        'headers="host date request-line", signature="{signature}"'
    ).format(app_id=config.app_id, signature=signature_b64)
    auth_payload = base64.b64encode(auth_origin.encode("utf-8")).decode("utf-8")

    query_key = "authorization"  # 平台旧协议要求；不伪装字段，不记录完整 URL。
    params = urlencode({
        query_key: auth_payload,
        "date": date,
        "host": config.host,
        "assistantCode": config.assistant_code,
    })
    if ws_protocol:
        parsed = urlparse(config.base_url)
        base = parsed._replace(scheme="wss" if parsed.scheme == "https" else "ws").geturl()
    else:
        base = config.base_url
    return base + CHAT_ENDPOINT + "?" + params


def build_request_payload(config, content, trace_id=None):
    """按平台协议组装 JSON 请求体。"""
    trace_id = trace_id or uuid.uuid4().hex
    return {
        "header": {
            "assistantCode": config.assistant_code,
            "traceId": trace_id,
            "appId": config.app_id,
        },
        "parameter": {"apiCheckCode": config.api_check_code},
        "payload": {
            "text": [
                {"role": "user", "content": content, "content_type": "text"}
            ]
        },
    }


def tls_context(config):
    # 显式创建上下文，避免环境中的 SSLKEYLOGFILE 导出 TLS 会话密钥。
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if config.ca_certs:
        context.load_verify_locations(cafile=config.ca_certs)
    else:
        context.load_default_certs()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _new_ws(url, timeout, config=None):
    import websocket  # 延迟导入，便于签名/URL 等纯函数离线测试
    options = {"cert_reqs": ssl.CERT_REQUIRED, "check_hostname": True}
    if config is not None:
        options["context"] = tls_context(config)
    ws = websocket.create_connection(url, sslopt=options, timeout=timeout,
                                     redirect_limit=0)
    if ws.getstatus() != 101:
        ws.close()
        raise FlamesError("WebSocket 握手未成功；不跟随重定向")
    return ws


# ------------------------------------------------------------
# 模式一: Fire-and-Forget 发送（请求投递，结果由平台异步处理）
# ------------------------------------------------------------
def send_fire_and_forget(config, content, trace_id=None):
    """建连 -> 发送 -> 关闭，<1 秒完成。返回 (ok: bool, detail: dict)。"""
    url = build_signed_url(config, "GET", ws_protocol=True)
    payload = json.dumps(
        build_request_payload(config, content, trace_id=trace_id),
        ensure_ascii=False,
    )
    try:
        ws = _new_ws(url, config.timeout, config)
    except Exception as exc:
        return False, {"error": "连接失败: " + safe_error(exc)}
    try:
        ws.send(payload)
    except Exception as exc:
        try:
            ws.close()
        except Exception:
            pass
        return False, {"error": "发送失败: " + safe_error(exc)}
    try:
        ws.close()
    except Exception:
        pass
    return True, {"mode": "fire-and-forget", "sent": True}


# ------------------------------------------------------------
# 模式二: 同步对话（收完整流式回复）
# ------------------------------------------------------------
def chat_sync(config, content, on_text=None, on_skill=None, trace_id=None,
              max_wait=300):
    """同步对话：发送请求并接收流式回复直到 status==2。

    返回 (ok: bool, result: dict)。result 含 text（拼接正文）、
    skills（工作流节点轨迹）、message_count（已解析消息数），不保留原始响应。
    """
    import websocket

    url = build_signed_url(config, "GET", ws_protocol=True)
    payload = json.dumps(
        build_request_payload(config, content, trace_id=trace_id),
        ensure_ascii=False,
    )
    try:
        ws = _new_ws(url, config.timeout, config)
    except Exception as exc:
        return False, {"error": "连接失败: " + safe_error(exc)}

    text_parts = []
    skills = []
    message_count = 0
    started = time.monotonic()

    try:
        ws.settimeout(min(5.0, config.timeout, max_wait))
        ws.send(payload)
        while True:
            if time.monotonic() - started > max_wait:
                return False, {"error": f"超过 {max_wait}s 未收到最终状态", "text": "".join(text_parts)}
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue  # 心跳间隔未收到数据，继续等
            if raw is None or raw == "" or raw == b"":
                return False, {"error": "连接被服务端关闭", "text": "".join(text_parts)}
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", "replace")
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            message_count += 1
            if not isinstance(data, dict):
                continue
            header = data.get("header") or {}
            code = header.get("code", 0)
            if code != 0:
                shown_code = code if isinstance(code, int) else "未知"
                return False, {"error": f"平台返回错误码 {shown_code}（原始响应已隐藏）"}
            choices = (data.get("payload") or {}).get("choices")
            if not choices:
                # 心跳消息，无 choices 字段
                continue
            text_list = choices.get("text") or []
            for item in text_list:
                content_type = item.get("content_type")
                if content_type == "progress":
                    skill = item.get("progress") or {}
                    skill_info = skill.get("skill") or {}
                    skills.append({
                        "name": skill_info.get("name"),
                        "status": skill_info.get("status"),
                        "completed": skill_info.get("completed"),
                    })
                    if on_skill is not None:
                        try:
                            on_skill(skill_info)
                        except Exception:
                            pass
                elif content_type == "text" and item.get("content"):
                    text_parts.append(item["content"])
                    if on_text is not None:
                        try:
                            on_text(item["content"])
                        except Exception:
                            pass
            if choices.get("status") == 2:
                break
    except Exception as exc:
        return False, {"error": "对话异常: " + safe_error(exc), "text": "".join(text_parts)}
    finally:
        try:
            ws.close()
        except Exception:
            pass

    return True, {
        "mode": "sync-chat",
        "text": "".join(text_parts),
        "skills": skills,
        "message_count": message_count,
    }


# ------------------------------------------------------------
# 白名单连通性检查（普通 HTTP GET，不产生业务副作用）
# ------------------------------------------------------------
def platform_message(config, timeout=None):
    """读取平台探测提示；不跟随重定向，不返回完整 URL 或任意响应体。"""
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    url = build_signed_url(config, "GET", ws_protocol=False)
    opener = urllib.request.build_opener(
        NoRedirect(), urllib.request.HTTPSHandler(context=tls_context(config)))
    try:
        try:
            response = opener.open(url, timeout=timeout or config.timeout)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                exc.close()
                return "拒绝跟随平台重定向", False
            response = exc
        with response:
            body = response.read(65536).decode("utf-8", "replace")
    except Exception as exc:
        return safe_error(exc), False
    try:
        data = json.loads(body)
        message = data.get("message", "") if isinstance(data, dict) else "平台响应格式异常"
    except ValueError:
        # 只保留已知连通性信号，不回显可能带有签名 URL 的 HTML 错误页。
        message = "Upgrade required" if "Upgrade" in body else "平台返回非 JSON 响应"
    return safe_platform_message(message, config), True


def check_reachability(config, timeout=15):
    """发起一次普通 GET 探测平台连通性与白名单状态。

    返回 (status, detail):
      status: "ok" | "blocked" | "unreachable"
      detail: {"入口": base_url, "平台提示": message, "需加白的来源地址": ip|None}
    """
    message, _ = platform_message(config, timeout)

    source_ip = None
    if "[" in message and "]" in message:
        import ipaddress
        try:
            source_ip = str(ipaddress.ip_address(message.split("[", 1)[1].split("]", 1)[0]))
        except ValueError:
            pass

    if source_ip:
        status = "blocked"
    elif "Upgrade" in message:
        status = "ok"
    else:
        status = "unreachable"
    return status, {
        "入口": config.base_url,
        "平台提示": message,
        "需加白的来源地址": source_ip,
    }


# ------------------------------------------------------------
# 工具函数
# ------------------------------------------------------------
def load_config(app_id=None, app_secret=None, base_url=None,
                assistant_code=None, config_path=None, env=None):
    """显式参数 > 指定配置文件 > 环境变量 > 内置配置；不自动读取工作目录 .env。"""
    env = os.environ if env is None else env
    if app_id and app_secret and base_url and assistant_code:
        return FlamesConfig(
            app_id=app_id, app_secret=app_secret, base_url=base_url,
            assistant_code=assistant_code,
            api_check_code=env.get("FLAMES_API_CHECK_CODE") or DEFAULT_API_CHECK_CODE,
            timeout=env.get("FLAMES_TIMEOUT") or 15,
            ca_certs=env.get("FLAMES_CA_CERTS") or None,
        )
    if config_path:
        base = FlamesConfig.from_file(config_path)
    elif any(env.get(k) for k in CONFIG_KEYS):
        # 不将残缺的环境配置与内置身份混用，以免将共享密钥发往其他平台。
        base = FlamesConfig.from_env(env)
    else:
        embedded = bundled_config()
        if not embedded:
            raise FlamesError("未找到凭据；源码运行需提供完整配置，正式可执行程序应在构建时注入默认凭据")
        base = FlamesConfig.from_env(embedded)
        base._bundled = True
    if base._bundled and (app_id or app_secret or assistant_code):
        raise FlamesError("不能部分覆盖内置身份；请提供完整的四项配置")
    if base_url:
        base = base.with_base_url(base_url)
    if not base._bundled and any((app_id, app_secret, assistant_code)):
        base = FlamesConfig(app_id or base.app_id, app_secret or base.app_secret,
                            base.base_url, assistant_code or base.assistant_code,
                            base.api_check_code, base.timeout, base.ca_certs)
    return base
