<div align="center">
  <img src="assets/Seedom-wordmark.svg" alt="Seedom" width="360">
  <h1>Seedom Launcher</h1>
  <p>拾点 VFX 的安装、启动与基础维护，一处完成。</p>
  <p><strong>Windows x64 · Seedom VFX 1.1.1</strong></p>
  <p><a href="https://github.com/DingBuDoa/SeedomLauncher/releases/latest/download/SeedomLauncher.exe"><strong>下载 Windows 安装器</strong></a></p>
</div>

Seedom Launcher 是面向 Windows 的独立安装器和启动器。运行一个 EXE，即可下载并安装拾点 VFX，之后也能从欢迎界面启动软件、检查文件完整性或卸载。

## 安装流程

安装器从官方 GitHub Release 下载 Seedom VFX 文件，校验每个分卷后合并并解压，再应用官方 1.1.1 补丁。整个过程显示下载速度、进度和预计剩余时间。

```mermaid
flowchart LR
    A[选择安装位置] --> B[下载并校验]
    B --> C[安装 Seedom VFX 1.1.1]
    C --> D[启动或管理软件]
```

安装器会在全部校验通过后才提交安装。取消或下载失败时保留缓存用于续传；安装成功后自动清理约 3.6 GB 的分卷缓存。可以选择创建桌面快捷方式。

## 已安装后的管理

启动器会识别自己的安装目录，并显示熟悉的 Seedom 欢迎页。页面提供三个居中的操作：

- **启动拾点**：直接使用软件自带的 Python 环境启动。
- **检查文件完整性**：按官方发行清单和补丁清单逐项核对 SHA-256，并报告缺失或更改的文件。
- **卸载拾点**：确认后删除该安装目录、安装缓存和启动器创建的桌面快捷方式。

完整性检查目前负责发现并报告问题，损坏文件的自动修复和版本更新正在后续开发中。

## 下载与安全

- 下载官方 Seedom VFX 1.1.0 的两个分卷，并应用官方 1.1.1 补丁。
- 在使用前核对分卷、合并包和补丁的 SHA-256。
- 支持并发下载、断点续传、失败重试和取消。
- 仅安装到空目录，不接管已有的便携版或其他文件。
- 遵循系统 HTTP/HTTPS 代理设置。网络加速器需覆盖启动器进程及 GitHub Release 下载域名。

## 下载

从 [GitHub Releases](https://github.com/DingBuDoa/SeedomLauncher/releases/latest) 下载 `SeedomLauncher.exe`。安装器以单文件形式发布，无需另外安装 Python、Qt 或 .NET。

## 从源码构建

需要 Windows x64 和 Python 3.13。在 PowerShell 中运行：

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
./build.ps1
```

构建产物位于 `artifacts/python/SeedomLauncher.exe`。开发界面可运行：

```powershell
.venv/Scripts/python.exe src/launcher.py
```

实际安装需要使用打包后的 EXE，因为安装完成时它会被复制到软件目录，作为启动器入口。

## 验证

运行本地小文件测试：

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -v
```

测试覆盖断点续传、损坏文件拒绝、取消、安装目录保护、内置补丁、完整性核对、卸载计划和安装界面。测试不下载 3.61 GB 的正式软件包；完整包端到端安装尚未验证。

## 技术与许可

界面使用 Python、PySide6 和 SVG，使用 PyInstaller 打包。PySide6/Qt 采用 LGPLv3、GPLv3 或商业许可，发布时需遵守适用条款，详见 [Qt for Python 许可说明](https://www.qt.io/qt-for-python)。

本项目与 [Seedom 主程序](https://github.com/DingBuDoa/Seedom) 独立开发，不包含主程序源码或运行库。
