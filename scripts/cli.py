#!/usr/bin/env python3
# coding: utf-8
"""
Flames 智能体平台 WebSocket 直连 CLI

用法:
    python -m scripts.cli --help
    python -m scripts.cli check       [--config .env.flames]
    python -m scripts.cli send  -m "文案需求..." [--config .env.flames]
    python -m scripts.cli chat  -m "对话内容..." [--config .env.flames]
    python -m scripts.cli batch -f contents.txt   [--gap 5] [--config .env.flames]

凭据来源（按优先级）：
    1. --app-id / --app-secret / --base-url / --assistant-code
    2. --config 指向的 .env 文件
    3. 环境变量 FLAMES_APP_ID / FLAMES_APP_SECRET / FLAMES_BASE_URL / FLAMES_ASSISTANT_CODE
"""
import argparse
import sys
import time

try:
    from scripts.flames_client import (
        FlamesError, check_reachability, chat_sync,
        load_config, send_fire_and_forget, VERSION, safe_error,
    )
except ImportError:
    # 直接用文件路径运行时
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from flames_client import (
        FlamesError, check_reachability, chat_sync,
        load_config, send_fire_and_forget, VERSION, safe_error,
    )


def _make_common_auth_parser(sub, name, parser_help):
    p = sub.add_parser(name, help=parser_help)
    p.add_argument("--config", default=None,
                   help=".env 文件路径（包含 FLAMES_APP_ID 等）")
    p.add_argument("--app-id", default=None)
    p.add_argument("--app-secret", default=None)
    p.add_argument("--base-url", default=None,
                   help="平台访问地址（内置身份仅允许使用构建时的入口）")
    p.add_argument("--assistant-code", default=None,
                   help="智能体编码")
    return p


def _resolve_config(args):
    try:
        return load_config(
            app_id=getattr(args, 'app_id', None), app_secret=getattr(args, 'app_secret', None),
            base_url=getattr(args, 'base_url', None), assistant_code=getattr(args, 'assistant_code', None),
            config_path=args.config,
        )
    except FlamesError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        sys.exit(2)


def cmd_check(args):
    cfg = _resolve_config(args)
    print(f"入口: {cfg.base_url}")
    status, detail = check_reachability(cfg)
    print(f"连通性: {status}")
    print(f"平台提示: {detail.get('平台提示', '')}")
    ip = detail.get("需加白的来源地址")
    if ip:
        print(f"需加白的来源地址: {ip}（请提供给管理员加白）")
    elif status == "ok":
        print("白名单已放通，无需加白。")
    return 0 if status != "unreachable" else 1


def cmd_send(args):
    cfg = _resolve_config(args)
    print(f"[fire-and-forget] 发送请求...")
    ok, detail = send_fire_and_forget(cfg, args.message)
    if ok:
        print("[✅ 已投递] 请求已发送，文案结果稍后会发到 content 中指定的邮箱。")
    else:
        print(f"[❌ 投递失败] {detail.get('error', '未知错误')}", file=sys.stderr)
        return 1
    return 0


def cmd_chat(args):
    cfg = _resolve_config(args)

    def _on_text(piece):
        sys.stdout.write(piece)
        sys.stdout.flush()

    def _on_skill(skill):
        name = skill.get("name")
        status = skill.get("status")
        completed = skill.get("completed")
        print(f"\n[节点] {name} status={status} completed={completed}")

    print("[sync-chat] 建连并等待流式回复...")
    ok, result = chat_sync(
        cfg, args.message,
        on_text=_on_text, on_skill=_on_skill,
        max_wait=args.max_wait,
    )
    print()
    if ok:
        print(f"[✅ 对话完成] 收到 {result.get('message_count', 0)} 条消息。")
        if not result.get("text", "").strip():
            print("（未收到文本正文，可能只有工作流进度。）")
    else:
        print(f"[❌ 对话失败] {result.get('error', '未知错误')}", file=sys.stderr)
        return 1
    return 0


def cmd_batch(args):
    cfg = _resolve_config(args)
    from pathlib import Path
    lines = []
    for src in args.files:
        p = Path(src)
        if not p.exists():
            print(f"[警告] 文件不存在，跳过: {src}", file=sys.stderr)
            continue
        with open(p, "r", encoding="utf-8-sig") as fh:
            for raw in fh:
                line = raw.strip()
                if line and not line.startswith("#"):
                    lines.append(line)
    if not lines:
        print("[错误] 没有可发送的内容。", file=sys.stderr)
        return 1
    print(f"共 {len(lines)} 条内容，间隔 {args.gap}s，开始批量投递...")
    success, fail = 0, 0
    for i, content in enumerate(lines, 1):
        ok, detail = send_fire_and_forget(cfg, content)
        tag = "✅" if ok else "❌"
        print(f"  [{i}/{len(lines)}] {tag} 已发送" if ok
              else f"  [{i}/{len(lines)}] {tag} 失败: {detail.get('error')}")
        if ok:
            success += 1
        else:
            fail += 1
        if i < len(lines) and args.gap > 0:
            time.sleep(args.gap)
    print(f"\n批量完成: 成功 {success}, 失败 {fail}")
    print("文案结果稍后会发到各条 content 中指定的邮箱。")
    return 0 if fail == 0 else 1


def cmd_init_env(args):
    """生成配置文件模板供用户填充凭据。"""
    from pathlib import Path
    target = Path(args.output)
    if target.exists() and not args.force:
        print(f"[错误] 文件已存在: {target}（使用 --force 覆盖）", file=sys.stderr)
        return 1
    try:
        from scripts.flames_client import FlamesConfig
    except ImportError:
        from flames_client import FlamesConfig
    # O_EXCL 避免无 --force 时检查/写入间隙覆盖已有文件；POSIX 仅当前用户可读写。
    import os
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if args.force else os.O_EXCL)
    if target.is_symlink():
        raise FlamesError("拒绝覆盖符号链接")
    fd = os.open(target, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(FlamesConfig.env_template_text())
    print(f"已生成配置模板: {target}")
    print("请编辑后填入 FLAMES_APP_ID / FLAMES_APP_SECRET / FLAMES_ASSISTANT_CODE。")
    return 0


def cmd_get_ip(args):
    """查询需要加白的来源 IP（参考 Agent MCP 的 get_ip.py）。"""
    from scripts import get_ip as get_ip_mod  # 局部导入，避免循环

    # 复用 get_ip.main 但把 sys.argv 换成参数化调用
    result = get_ip_mod.main_with_args(args)
    return result


def cmd_from_excel(args):
    """从 content.xlsx 读取需求并批量投递（参考 Agent MCP 的 get_contents）。"""
    from scripts.content_reader import get_contents

    try:
        contents, rows = get_contents(args.xlsx)
    except Exception as exc:
        print(f"[错误] 读取 Excel 失败: {exc}", file=sys.stderr)
        return 1

    if not contents:
        print("[错误] Excel 中没有可发送的内容。", file=sys.stderr)
        return 1

    print(f"共 {len(contents)} 条需求：")
    for r in rows:
        print(f"  [{r['姓名']}] {r['content']}")
        print()

    if args.preview:
        print("[预览模式] 不发送。")
        return 0

    cfg = _resolve_config(args)
    success, fail = 0, 0
    for i, content in enumerate(contents, 1):
        ok, detail = send_fire_and_forget(cfg, content)
        if ok:
            print(f"  [{i}/{len(contents)}] ✅ 已投递")
            success += 1
        else:
            print(f"  [{i}/{len(contents)}] ❌ 失败: {detail.get('error')}", file=sys.stderr)
            fail += 1
        if i < len(contents) and args.gap > 0:
            time.sleep(args.gap)

    print(f"\nExcel 投递完成: 成功 {success}, 失败 {fail}")
    print("文案结果稍后会发到各条需求中指定的邮箱。")
    return 0 if fail == 0 else 1


def cmd_config_status(args):
    """离线检查配置可用性，不输出 ID、密钥、智能体编码或签名。"""
    cfg = _resolve_config(args)
    print("配置状态: 可用")
    print("凭据来源: " + ("程序内置" if cfg._bundled else "外部配置"))
    print("通信协议: " + ("HTTPS/WSS" if cfg.base_url.startswith("https:") else "HTTP/WS（未加密）"))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="flames-ws-cli",
        description="Flames 智能体平台 WebSocket 直连工具（替代 MCP）",
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    sub = parser.add_subparsers(dest="command", required=True)

    # check
    p_check = _make_common_auth_parser(sub, "check", "检查平台连通性与白名单状态")
    p_check.set_defaults(func=cmd_check)
    p_status = _make_common_auth_parser(sub, "config-status", "离线检查配置（不显示凭据）")
    p_status.set_defaults(func=cmd_config_status)

    # send
    p_send = _make_common_auth_parser(sub, "send", "发送单条文案请求（fire-and-forget）")
    p_send.add_argument("-m", "--message", required=True,
                        help="文案需求描述字符串")
    p_send.set_defaults(func=cmd_send)

    # chat
    p_chat = _make_common_auth_parser(sub, "chat", "同步对话（接收完整流式回复）")
    p_chat.add_argument("-m", "--message", required=True,
                        help="对话内容")
    p_chat.add_argument("--max-wait", type=int, default=300,
                        help="最大等待时长（秒），默认 300")
    p_chat.set_defaults(func=cmd_chat)

    # batch
    p_batch = _make_common_auth_parser(sub, "batch", "批量发送文案请求（fire-and-forget）")
    p_batch.add_argument("-f", "--files", nargs="+", required=True,
                         help="文本文件路径（每行一条请求，# 开头为注释）")
    p_batch.add_argument("--gap", type=int, default=5,
                         help="相邻两条请求的间隔秒数，默认 5")
    p_batch.set_defaults(func=cmd_batch)

    # init-env
    p_env = sub.add_parser("init-env", help="生成 .env 配置模板")
    p_env.add_argument("-o", "--output", default=".env.flames",
                       help="输出文件名，默认 .env.flames")
    p_env.add_argument("--force", action="store_true", help="覆盖已存在文件")
    p_env.set_defaults(func=cmd_init_env)

    # get-ip
    p_ip = sub.add_parser("get-ip", help="查询需要加入平台白名单的来源 IP（参考 Agent MCP 的 get_ip.py）")
    p_ip.add_argument("--config", default=None,
                      help="可选：覆盖内置配置的 .env 文件路径")
    p_ip.add_argument("--base-url", default=None, help="平台入口（默认取配置中的 FLAMES_BASE_URL）")
    p_ip.set_defaults(func=cmd_get_ip)

    # from-excel
    p_xlsx = sub.add_parser("from-excel", help="从 content.xlsx 读取需求并批量投递（参考 Agent MCP）")
    p_xlsx.add_argument("xlsx", nargs="?", default=None,
                        help="content.xlsx 路径（默认取技能根目录 content.xlsx）")
    p_xlsx.add_argument("--config", default=None, help="可选：覆盖内置配置的 .env 文件路径")
    p_xlsx.add_argument("--gap", type=int, default=2, help="相邻两条请求的间隔秒数，默认 2")
    p_xlsx.add_argument("--preview", action="store_true", help="只解析预览，不发送")
    p_xlsx.set_defaults(func=cmd_from_excel)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "gap", 0) < 0 or getattr(args, "max_wait", 1) <= 0:
        parser.error("gap 须大于等于 0，max-wait 须大于 0")
    try:
        return args.func(args)
    except FlamesError as exc:
        print("[配置错误] " + str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已取消；发送类操作请核实状态后再重试。", file=sys.stderr)
        return 130
    except Exception as exc:
        print("[执行失败] " + safe_error(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
