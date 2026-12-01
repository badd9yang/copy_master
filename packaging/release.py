"""将已构建程序组装为单个可安装 skill.zip；只采用明确列出的文件。"""
import argparse
import hashlib
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.flames_client import VERSION

EXPECTED = {"windows/x64": "flames-ws-cli.exe", "linux/x64": "flames-ws-cli",
            "macos/x64": "flames-ws-cli", "macos/arm64": "flames-ws-cli"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "release")
    parser.add_argument("--allow-partial", action="store_true", help="仅用于本机验证，不标记为完整跨平台包")
    args = parser.parse_args(argv)
    available = [key for key, name in EXPECTED.items() if (ROOT / "assets/bin" / key / name).is_file()]
    missing = sorted(set(EXPECTED) - set(available))
    if missing and not args.allow_partial:
        raise SystemExit("缺少构建产物: " + ", ".join(missing))
    if not available:
        raise SystemExit("没有可执行程序")
    files = [ROOT / "SKILL.md", ROOT / "agents/openai.yaml"]
    files += list((ROOT / "assets").glob("*.svg"))
    files += [p for p in (ROOT / "references").iterdir() if p.suffix in (".md", ".json", ".txt")]
    files += [ROOT / "assets/bin" / key / EXPECTED[key] for key in available]
    suffix = "-local-" + "-".join(key.replace("/", "-") for key in available) if missing else ""
    args.output.mkdir(parents=True, exist_ok=True)
    target = args.output / ("flames-ws-client-v" + VERSION + suffix + ".zip")
    checksums = []
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(files):
            relative = path.relative_to(ROOT).as_posix()
            if path.name.startswith(".env") or path.is_symlink():
                raise SystemExit("交付文件检查失败")
            content = path.read_bytes()
            archive.write(path, "flames-ws-client/" + relative)
            checksums.append(hashlib.sha256(content).hexdigest() + "  " + relative)
        archive.writestr("flames-ws-client/references/SHA256SUMS.txt", "\n".join(checksums) + "\n")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".zip.sha256").write_text(digest + "  " + target.name + "\n", encoding="ascii")
    print("已生成: " + str(target))
    if missing:
        print("本机验证包；尚缺: " + ", ".join(missing))


if __name__ == "__main__":
    main()
