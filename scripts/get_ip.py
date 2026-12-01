# coding: utf-8
"""查询本机地址及平台报告的白名单来源；统一复用客户端配置与探测逻辑。"""
import ipaddress
import socket
import sys
from pathlib import Path

# 兼容两种运行方式:
#   1. python -m scripts.get_ip           -> 使用 scripts.flames_client
#   2. python scripts/get_ip.py           -> 使用同目录 flames_client
try:
    from scripts.flames_client import (  # noqa: F401
        FlamesConfig, build_signed_url, load_config, platform_message,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from flames_client import FlamesConfig, build_signed_url, load_config, platform_message  # noqa: E402,F401


def get_hostname():
    return socket.gethostname()


def get_local_ip():
    """只查询本机地址，不依赖外部公共 DNS/探测服务。"""
    try:
        return socket.gethostbyname(get_hostname())
    except Exception:
        return "127.0.0.1"


def get_all_ipv4():
    """获取本机所有网卡的 IPv4 地址(排除回环与 169.254 自动分配地址)"""
    ips = set()
    try:
        for info in socket.getaddrinfo(get_hostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    ips.add(get_local_ip())
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


def parse_whitelist_ip(message):
    """从平台提示里取出方括号中的来源地址, 例如 '请求服务器[10.191.35.25]不在白名单中'"""
    if "[" in message and "]" in message:
        try:
            return str(ipaddress.ip_address(message.split("[", 1)[1].split("]", 1)[0]))
        except ValueError:
            pass
    return None


def get_platform_ip(config, timeout=15):
    """请求聊天接口, 返回 (平台原始提示, 平台看到的来源地址或 None)"""
    message, _ = platform_message(config, timeout)
    return message, parse_whitelist_ip(message)


def run(config_path, base_url=None, out=sys.stdout):
    """执行查询并把结果打印到 out，返回退出码。"""
    try:
        cfg = load_config(config_path=config_path, base_url=base_url)
    except Exception as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 1

    print("主机名   :", get_hostname(), file=out)
    print("本机IPv4 :", ", ".join(get_all_ipv4()), file=out)
    print("请求入口 :", cfg.base_url, file=out)

    message, source_ip = get_platform_ip(cfg)
    print("平台提示 :", message, file=out)

    if source_ip:
        print("\n>>> 需要加入白名单的地址:", source_ip, file=out)
        print("    (该地址由平台侧返回, 已包含 NAT/VPN 后的真实来源)", file=out)
    elif "Upgrade" in message:
        print("\n>>> 该来源已被放通, 无需再加白名单", file=out)
        print("    (平台只在来源被拦截时才返回该地址, 放通后不会再有)", file=out)
    else:
        print("\n>>> 未取到平台侧来源地址", file=out)
        print("    若入口不可达、且本机是直连内网地址访问平台,", file=out)
        print("    则上面 [本机IPv4] 中的办公网地址通常就是要加白的地址。", file=out)
        return 1
    return 0


def main():
    import argparse

    parser = argparse.ArgumentParser(description="获取需要加入平台白名单的来源 IP")
    parser.add_argument("--config", default=None, help="可选：覆盖内置配置的 .env 文件路径")
    parser.add_argument("--base-url", default=None,
                        help="平台入口(默认取配置文件中的 FLAMES_BASE_URL)")
    args = parser.parse_args()
    return run(config_path=args.config, base_url=args.base_url)


def main_with_args(args):
    """供 cli.py cmd_get_ip 参数化调用。"""
    return run(config_path=args.config, base_url=args.base_url)


if __name__ == "__main__":
    sys.exit(main())
