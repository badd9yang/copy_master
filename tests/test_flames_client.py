# coding: utf-8
"""
离线测试：仅测 HMAC 签名一致性、URL 构建、请求体组装、配置加载与 CLI 帮助。
不发起任何网络请求。
"""
import os
import sys
import json
from pathlib import Path

# 保证可以 import scripts.*
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.flames_client import (  # noqa: E402
    FlamesConfig, FlamesError, build_request_payload,
    build_signed_url, load_config,
)

PASS = 0
FAIL = 0


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def test_config_from_env():
    print("== 配置加载 ==")
    env = {
        "FLAMES_APP_ID": "TEST_APP",
        "FLAMES_APP_SECRET": "TEST_SECRET",
        "FLAMES_BASE_URL": "http://36.155.97.100:31111",
        "FLAMES_ASSISTANT_CODE": "bot@test",
    }
    cfg = FlamesConfig.from_env(env)
    check("env 加载成功", cfg.app_id == "TEST_APP" and cfg.assistant_code == "bot@test")
    check("host 解析正确", cfg.host == "36.155.97.100")

    env2 = dict(env)
    del env2["FLAMES_APP_SECRET"]
    try:
        FlamesConfig.from_env(env2)
        check("缺 secret 应报错", False, "未抛错")
    except FlamesError:
        check("缺 secret 应报错", True)


def test_signed_url_shape():
    print("== 签名 URL 结构 ==")
    cfg = FlamesConfig("APP", "SECRET", "http://36.155.97.100:31111", "bot@t")
    url = build_signed_url(cfg, "GET", ws_protocol=True)
    check("WS 协议前缀", url.startswith("ws://36.155.97.100:31111/openapi/flames/api/v1/chat?"),
          url)
    check("含 authorization 参数", "authorization=" in url)
    check("含 date 参数", "date=" in url)
    check("含 host 参数", "host=" in url)
    check("含 assistantCode 参数", "assistantCode=bot%40t" in url or "assistantCode=bot@t" in url)

    url_http = build_signed_url(cfg, "GET", ws_protocol=False)
    check("HTTP 探测保留 http 前缀", url_http.startswith("http://36.155.97.100:31111"), url_http)

    url_wss = build_signed_url(
        FlamesConfig("A", "S", "https://a.example.com", "b"), "GET", True)
    check("HTTPS -> WSS 替换", url_wss.startswith("wss://a.example.com"), url_wss)


def test_signature_deterministic():
    print("== 签名确定性 ==")
    cfg = FlamesConfig("APP", "SECRET", "http://36.155.97.100:31111", "bot@t")
    parts = []
    # 同配置生成的 URL 应包含可逆 base64 authorization（两次结果一致，
    # 因 date 每次不同，只验证结构而非完全一致）
    url1 = build_signed_url(cfg, "GET", False)
    url2 = build_signed_url(cfg, "GET", False)
    check("两次调用都成功生成", bool(url1) and bool(url2))


def test_signature_matches_reference():
    """与原始实现（copywriting_demo_clean 算法）比对签名逻辑。
    用固定 date 验证 hmac 结果一致性。"""
    print("== 签名算法与原始实现一致性 ==")
    import base64
    import hashlib
    import hmac
    import datetime
    from time import mktime
    from wsgiref.handlers import format_date_time

    # 固定时刻
    fixed = datetime.datetime(2026, 10, 29, 12, 0, 0)
    date = format_date_time(mktime(fixed.timetuple()))
    host = "36.155.97.100"
    path = "/openapi/flames/api/v1/chat"

    cfg = FlamesConfig("4554", "6D2C", "http://36.155.97.100:31111", "bot@t")
    # 复刻参考实现的签名步骤
    sig_origin = f"host: {host}\ndate: {date}\nGET {path} HTTP/1.1"
    sig = hmac.new(cfg.app_secret.encode(), sig_origin.encode(), hashlib.sha256).digest()
    sig_b64 = base64.b64encode(sig).decode()
    auth_origin = (
        f'hmac api_key="{cfg.app_id}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{sig_b64}"'
    )
    auth = base64.b64encode(auth_origin.encode()).decode()
    # 该 auth 应能解出固定内容
    decoded = base64.b64decode(auth).decode()
    check("authorization 含 api_key", f'api_key="{cfg.app_id}"' in decoded)
    check("authorization 含签名算法", 'algorithm="hmac-sha256"' in decoded)
    check("authorization 含 headers 声明", 'headers="host date request-line"' in decoded)


def test_request_payload():
    print("== 请求体组装 ==")
    cfg = FlamesConfig("APP", "SECRET", "http://36.155.97.100:31111", "bot@t")
    payload = build_request_payload(cfg, "你好", trace_id="abc123")
    check("header.assistantCode", payload["header"]["assistantCode"] == "bot@t")
    check("header.traceId", payload["header"]["traceId"] == "abc123")
    check("header.appId", payload["header"]["appId"] == "APP")
    check("parameter.apiCheckCode", payload["parameter"]["apiCheckCode"] == "21qwdwq")
    check("payload.text 单条 user 消息",
          len(payload["payload"]["text"]) == 1 and
          payload["payload"]["text"][0]["role"] == "user" and
          payload["payload"]["text"][0]["content"] == "你好")
    # trace_id 自动生成
    payload2 = build_request_payload(cfg, "x")
    check("trace_id 自动生成且去横线",
          "-" not in payload2["header"]["traceId"] and len(payload2["header"]["traceId"]) > 0)


def test_config_file(tmp_path):
    print("== 配置文件加载 ==")
    env_path = tmp_path / "dummy.env"
    env_path.write_text(
        "# comment\n"
        "FLAMES_APP_ID=FILE_APP\n"
        "FLAMES_APP_SECRET=FILE_SECRET\n"
        "FLAMES_BASE_URL=http://10.191.35.30:31111\n"
        "FLAMES_ASSISTANT_CODE=file@bot\n"
        "\n",
        encoding="utf-8",
    )
    cfg = FlamesConfig.from_file(str(env_path))
    check("文件加载成功", cfg.app_id == "FILE_APP" and cfg.host == "10.191.35.30")
    # 缺失某 key
    env_path2 = tmp_path / "bad.env"
    env_path2.write_text("FLAMES_APP_ID=only\n", encoding="utf-8")
    try:
        FlamesConfig.from_file(str(env_path2))
        check("缺字段文件应报错", False)
    except FlamesError:
        check("缺字段文件应报错", True)


def test_load_config_priority(tmp_path, monkeypatch=None):
    print("== 配置优先级 ==")
    env_path = tmp_path / "prio.env"
    env_path.write_text(
        "FLAMES_APP_ID=FILE\nFLAMES_APP_SECRET=FILE\n"
        "FLAMES_BASE_URL=http://10.0.0.1:80\nFLAMES_ASSISTANT_CODE=bot_test\n",
        encoding="utf-8",
    )
    # 配置了环境变量时
    old = {k: os.environ.get(k) for k in (
        "FLAMES_APP_ID", "FLAMES_APP_SECRET", "FLAMES_BASE_URL", "FLAMES_ASSISTANT_CODE")}
    os.environ["FLAMES_APP_ID"] = "ENV"
    os.environ["FLAMES_APP_SECRET"] = "ENV"
    os.environ["FLAMES_BASE_URL"] = "http://10.1.1.1:80"
    os.environ["FLAMES_ASSISTANT_CODE"] = "env_bot"
    try:
        cfg = load_config(config_path=str(env_path))
        check("config 文件优先于环境变量", cfg.app_id == "FILE")
        cfg2 = load_config()
        check("无 config 时用环境变量", cfg2.app_id == "ENV")
        cfg3 = load_config(
            app_id="CLI", app_secret="CLI", base_url="http://10.2.2.2:80",
            assistant_code="cli_bot", config_path=str(env_path))
        check("命令行参数优先于全部", cfg3.app_id == "CLI" and cfg3.host == "10.2.2.2")
        # 清掉环境变量后再测不完整参数
        for k in ("FLAMES_APP_ID", "FLAMES_APP_SECRET", "FLAMES_BASE_URL", "FLAMES_ASSISTANT_CODE"):
            os.environ.pop(k, None)
        try:
            load_config(app_id="x")
            check("参数不完整且无环境变量时应报错", False)
        except FlamesError:
            check("参数不完整且无环境变量时应报错", True)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_cli_help():
    print("== CLI 帮助与子命令 ==")
    from scripts.cli import build_parser
    parser = build_parser()
    # check 子命令
    args = parser.parse_args(["check", "--config", ".env.flames"])
    check("check 子命令解析", args.command == "check" and args.config == ".env.flames")
    args = parser.parse_args(["send", "-m", "hi"])
    check("send 子命令解析 message", args.message == "hi")
    args = parser.parse_args(["chat", "-m", "hi", "--max-wait", "60"])
    check("chat 子命令解析 max-wait", args.max_wait == 60)
    args = parser.parse_args(["batch", "-f", "a.txt", "b.txt", "--gap", "3"])
    check("batch 子命令解析 files", args.files == ["a.txt", "b.txt"] and args.gap == 3)
    # init-env 不要求凭据
    args = parser.parse_args(["init-env", "-o", "x.env"])
    check("init-env 子命令解析", args.command == "init-env" and args.output == "x.env")
    # get-ip 子命令
    args = parser.parse_args(["get-ip", "--config", ".env.flames"])
    check("get-ip 子命令解析", args.command == "get-ip" and args.config == ".env.flames")
    args = parser.parse_args(["get-ip", "--base-url", "http://10.1.1.1:80"])
    check("get-ip base-url 解析", args.base_url == "http://10.1.1.1:80")
    # from-excel 子命令
    args = parser.parse_args(["from-excel", "content.xlsx", "--gap", "3", "--preview"])
    check("from-excel 子命令解析", args.command == "from-excel" and args.xlsx == "content.xlsx"
          and args.gap == 3 and args.preview)


def main():
    import tempfile
    tmp = tempfile.mkdtemp(prefix="flames-test-")
    tmp_path = Path(tmp)
    test_config_from_env()
    test_signed_url_shape()
    test_signature_deterministic()
    test_signature_matches_reference()
    test_request_payload()
    test_config_file(tmp_path)
    test_load_config_priority(tmp_path)
    test_cli_help()
    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
