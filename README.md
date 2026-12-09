# Win2Linux

一个使用 Python / Tkinter 编写的 Windows 图形界面 SFTP 上传工具。可将一个或多个文件、整个目录上传到 Linux 的指定目录，并在上传前进行内容查重。

- 项目地址：https://github.com/JachinLin123/win2linux
- Windows 下载：https://github.com/JachinLin123/win2linux/releases/latest/download/Win2Linux.exe

## 功能

- 支持密码、SSH 私钥及私钥口令登录。
- 支持多文件和目录递归上传，保留所选目录的名称及内部结构，也会创建空目录。
- 按“远端相对路径（含文件名）+ 文件内容”判断重复。
- 同名文件先比较大小，大小一致时再计算本地与远端 SHA-256。
- 默认由 Linux 服务端批量执行 `sha256sum`，无需把远端文件内容下载回 Windows；不支持时自动使用兼容模式。
- 同名但内容不同时，可选择覆盖远端或保留远端并跳过。
- 文件先上传为同目录临时文件，大小校验通过后再替换正式目标。
- 显示逐文件日志、总进度、上传/跳过/失败统计，支持取消任务。
- 自动保存连接与界面配置；**不会保存密码或私钥口令**。
- 可测试 SSH 连接，支持首次信任并保存 Linux 主机指纹。

## 查重规则

| 远端情况 | 处理结果 |
| --- | --- |
| 同名、同大小、SHA-256 相同 | 跳过 |
| 同名、大小不同 | 按冲突设置覆盖或跳过 |
| 同名、同大小但 SHA-256 不同 | 按冲突设置覆盖或跳过 |
| 名称不同，即使内容相同 | 照常上传，不算重复 |
| 远端不存在 | 上传 |

目录上传时，比较路径包含所选目录名。例如，本地 `reports/a.txt` 会上传到 `<远端目录>/reports/a.txt`。

## 直接使用 EXE

1. 打开 `Win2Linux.exe`。
2. 填写 Linux 主机地址、SSH 端口、用户名和远端绝对目录，例如 `/home/dev/uploads`。
3. 输入密码，或选择 SSH 私钥；私钥有口令时填写私钥口令。
4. 点击“测试连接”。
5. 添加文件或目录，选择同名异内容文件的处理方式，然后点击“开始上传”。

> Linux 服务端需要启用 SSH/SFTP。远端目录不存在时会自动逐级创建，因此 SSH 用户必须具有相应父目录的写权限。

## 配置与安全

Windows 下默认保存位置：

- 配置：`%APPDATA%\Win2Linux\config.json`
- 已信任的 SSH 主机指纹：`%APPDATA%\Win2Linux\known_hosts`

密码和私钥口令只保存在当前进程内存中，不写入配置文件。主机指纹用于识别服务器；如果指纹发生变化，程序会拒绝连接。对安全性要求较高时，可取消“首次连接时信任并保存主机指纹”，并预先将可信主机写入 `known_hosts`。

## 从源码运行

需要 Windows 10/11 和 Python 3.12（其他较新的 Python 3 版本通常也可运行）。

```bat
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python main.py
```

## 构建 EXE

直接双击 `build.bat`，或执行：

```bat
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests -v
python -m PyInstaller --noconfirm --clean Win2Linux.spec
```

输出文件为 `dist\Win2Linux.exe`，是无需安装 Python 的单文件 Windows x64 程序。

## 测试

```bat
python -m unittest discover -s tests -v
python main.py --smoke-test
```

单元测试覆盖路径保留、空目录、同内容不同名称、同名同内容跳过、同名异内容覆盖/跳过、同大小异内容和配置读写。实际 SFTP 传输仍需连接你的 Linux 主机做最终联调。

## GitHub Actions

推送 `v*` 标签时，工作流会在 Windows 环境运行测试、构建 EXE、执行冒烟测试，并将 EXE 附加到对应 Release。也可在 Actions 页面手动运行构建，只下载构建产物而不创建 Release。

## 许可

MIT License
