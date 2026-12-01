"""本机构建单文件程序。真实凭据仅注入临时源码，不写回仓库。"""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.flames_client import CONFIG_KEYS, FlamesConfig, VERSION


def platform_key():
    system = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}.get(platform.system())
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower())
    if not system or not arch:
        raise ValueError("不支持的操作系统或 CPU 架构")
    return system + "/" + arch


def credentials(path):
    if path:
        # 读取指定文件而不输出其内容；默认不读取当前目录 .env。
        cfg = FlamesConfig.from_file(path)
        return dict(zip(CONFIG_KEYS, (cfg.app_id, cfg.app_secret, cfg.base_url, cfg.assistant_code)),
                    FLAMES_API_CHECK_CODE=cfg.api_check_code, FLAMES_TIMEOUT=str(cfg.timeout))
    data = {k: os.environ.get(k, "") for k in CONFIG_KEYS}
    for key in ("FLAMES_API_CHECK_CODE", "FLAMES_TIMEOUT"):
        if os.environ.get(key):
            data[key] = os.environ[key]
    FlamesConfig.from_env(data)
    return data


def write_license_notices():
    sections = ["Third-party notices for Flames CLI " + VERSION]
    for name in ("websocket-client", "openpyxl", "et-xmlfile", "defusedxml", "pyinstaller"):
        dist = importlib.metadata.distribution(name)
        sections.append("\n=== " + name + " " + dist.version + " ===\n")
        for entry in dist.files or []:
            if (".dist-info/" in str(entry).replace("\\", "/") and
                    any(word in entry.name.upper() for word in ("LICENSE", "COPYING", "NOTICE"))):
                path = dist.locate_file(entry)
                if path.is_file():
                    sections.append(path.read_text(encoding="utf-8", errors="replace"))
    for path in (Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE"):
        if path.is_file():
            sections.append("\n=== Python ===\n" + path.read_text(encoding="utf-8", errors="replace"))
            break
    (ROOT / "references" / "third-party-licenses.txt").write_text("\n".join(sections), encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials-file", help="仅构建机使用，不复制进交付包")
    parser.add_argument("--output", type=Path, default=ROOT / "assets" / "bin")
    args = parser.parse_args(argv)
    data = credentials(args.credentials_file)
    destination = args.output.resolve() / platform_key()
    destination.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".build-", dir=ROOT)).resolve()
    if stage.parent != ROOT.resolve() or not stage.name.startswith(".build-"):
        raise RuntimeError("临时构建目录校验失败")
    try:
        shutil.copytree(ROOT / "scripts", stage / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (stage / "scripts" / "_bundled_config.py").write_text("CONFIG = " + repr(data) + "\n", encoding="utf-8")
        shutil.copy2(ROOT / "packaging" / "flames_cli_entry.py", stage / "entry.py")
        cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--noupx",
               "--onefile", "--console", "--name", "flames-ws-cli", "--paths", str(stage),
               "--hidden-import", "websocket", "--hidden-import", "scripts._bundled_config",
               "--hidden-import", "defusedxml.ElementTree", "--distpath", str(stage / "dist"),
               "--workpath", str(stage / "build"), "--specpath", str(stage), str(stage / "entry.py")]
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("FLAMES_")}
        subprocess.run(cmd, cwd=stage, env=clean_env, check=True)
        name = "flames-ws-cli.exe" if platform.system() == "Windows" else "flames-ws-cli"
        binary = destination / name
        shutil.copy2(stage / "dist" / name, binary)
        binary.chmod(0o755)
        subprocess.run([str(binary), "--version"], env=clean_env, check=True)
        subprocess.run([str(binary), "config-status"], env=clean_env, check=True)
        # 单独记录清单，不把凭据或配置值写入清单。
        manifest = {"version": VERSION, "platform": platform_key(), "python": platform.python_version(),
                    "dependencies": {p: importlib.metadata.version(p) for p in
                                     ("websocket-client", "openpyxl", "defusedxml", "pyinstaller")}}
        (ROOT / "references" / ("build-" + platform_key().replace("/", "-") + ".json")).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        write_license_notices()
        print("构建完成: " + str(binary))
    finally:
        # stage 已校验为当前项目下本次创建的临时目录。
        shutil.rmtree(stage)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        # 不打印异常消息，防止第三方工具将配置内容包含在异常中。
        print("构建失败: " + type(exc).__name__, file=sys.stderr)
        sys.exit(1)
