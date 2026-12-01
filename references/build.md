# 构建及单包交付（维护者）

仓库保留源码和工作流；用户只安装最终一个 skill.zip，不需要分别安装源码包或运行时。

## GitHub Actions

仓库 Settings → Secrets and variables → Actions 中设置四项 Repository secrets：FLAMES_APP_ID、FLAMES_APP_SECRET、FLAMES_BASE_URL、FLAMES_ASSISTANT_CODE。值使用原配置，不写入聊天或源码。Secrets 在打包步骤注入，不输出值；只能保护构建注入过程，不能保护分发后的密钥。

手动运行 Build skill 工作流。分别在 Windows x64、Ubuntu 22.04 x64、macOS Intel x64、macOS arm64 测试构建，再聚合为 flames-ws-client-v1.1.0.zip，附 SHA256。四个目标缺一就失败，不输出伪完整包。macOS 未签名/公证；Linux 要求 glibc 2.35+，不含 Alpine/musl、Linux ARM、Windows ARM。

默认不自动发布 Release 或 Skill Hub。下载最终 skill-v1.1.0 artifact，其中的 zip 为可安装包。各平台中间程序保留 1 天，最终产物保留 7 天；有权限的仓库/Actions 用户可能下载含密钥的程序。仅手动触发，仓库权限只读，不在外部 PR 上注入密钥。

## 本机构建

使用干净 Python 3.11 环境，在项目根目录：

```text
python -m pip install -r requirements-build.txt
python tests/test_flames_client.py
python -m unittest discover -s tests -p test_hardening.py -v
python packaging/build.py --credentials-file <仅构建机可读的原配置绝对路径>
python packaging/release.py
```

build.py 在项目下创建一次性 .build-* 目录，写入配置、构建、离线检查后清理。不要把真实配置复制到仓库。PyInstaller 必须在目标系统原生构建。

只有本机产物时可用 `python packaging/release.py --allow-partial` 生成明确标注系统的本机验证包，不是完整跨平台包。完整包要求：

```text
assets/bin/windows/x64/flames-ws-cli.exe
assets/bin/linux/x64/flames-ws-cli
assets/bin/macos/x64/flames-ws-cli
assets/bin/macos/arm64/flames-ws-cli
```

保留原模块结构。scripts/_bundled_config.py 是空占位，实际凭据仅写入临时构建副本。源码开发用虚拟配置，不要把真实密钥写回占位模块。
