# SeedomLauncher

SeedomVFX 的独立 Windows 启动器项目。

当前提供可运行的在线安装器：欢迎页、安装设置、确认安装、进度与完成页。
点击“开始安装”会真实下载官方分卷，校验、解压并应用内置补丁，最终安装 SeedomVFX 1.1.1。
安装目录必须为空，不接管现有便携版。安装完成后可启动软件。

## 构建与预览

在 Windows PowerShell 中运行 `./build.ps1`，生成 `artifacts/python/SeedomLauncher.exe`。
使用 Python + PySide6，PyInstaller 打包成单文件 EXE。
运行打包后的 EXE 不需要另装 Python、Qt 或 .NET。

源码开发需要 Python 3.13，先创建虚拟环境并安装依赖：

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe src/launcher.py
```

然后运行 `./build.ps1` 打包。也可以用 `./build.ps1 -Python C:/path/to/python.exe` 指定构建环境。
PySide6 / Qt 使用 LGPLv3 / GPLv3 / 商业许可；发布时需遵守适用许可条款，来源：https://www.qt.io/qt-for-python 。

`assets/Seedom-wordmark.svg` 是根据提供的 Logo 图片描摹生成的矢量路径，
界面通过 Qt SVG 直接显示，缩放时不依赖位图或字体。
官方 1.1.1 补丁已内置，构建时和安装时均检查 SHA-256。

## 安装行为

- 下载官方 v1.1.0 的两个完整包分卷，合并后应用内置 v1.1.1 补丁；界面展示最终安装版本 1.1.1。
- 固定分卷大小与 SHA-256、合并包 SHA-256、补丁 SHA-256，验证后才使用。
- 断点续传、失败重试、取消保留下载；支持不提供 Range 的服务器自动重新下载。
- 两个分卷同时下载，显示总下载速度与预计下载剩余时间（不含后续校验、解压和安装）；续传缓存不计入实时网速。跟随系统 HTTP/HTTPS 代理配置；加速器需覆盖安装器与 GitHub Release 下载域名。
- 在目标目录同盘的临时文件夹完成解压与补丁验证，最后移动到空安装目录。
- 可选桌面快捷方式指向安装目录中的启动器 EXE，带应用图标；不覆盖同名快捷方式。
- 已安装启动器再次打开后显示欢迎界面，并在中央竖向排列启动、完整性检查和卸载按钮。
- 完整性检查对照安装包和补丁清单逐文件核对 SHA-256，列出缺失或更改的文件。
- 卸载前会确认，并在启动器退出后删除该安装目录、下载缓存及其创建的桌面快捷方式。
- 下载缓存：安装中位于 `<安装目录>/.seedom-downloads/1.1.1/`，取消或失败后保留以便续传，安装成功后自动清理。
- 安装日志：`%LOCALAPPDATA%/SeedomLauncher/installer.log`。
- 源码运行支持界面开发；实际安装请使用打包 EXE，确保能复制独立启动器。

修复缺失文件、重装和启动器自身更新仍待后续实现。

## 验证

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -v
```

测试通过本地 HTTP 小分卷验证续传、损坏检测、取消、目录保护、真实内置补丁、
补丁备份回退、快捷方式创建和后台安装界面。测试不下载 3.61 GB 正式包；
尚未完成真实完整包的端到端安装及解算测试。

## 计划功能

- 在线下载并安装 SeedomVFX，显示下载进度，支持断点续传。
- 提供带图标的启动入口与桌面快捷方式。
- 检查软件文件完整性并报告缺失或损坏文件。
- 卸载安装器管理的版本。
- 修复缺失文件、更新、重装和启动器自更新仍在后续计划中。
- 通过独立下载清单获取组件版本、下载地址、大小及 SHA-256。

## 开发方向

使用 Python + PySide6，面向 Windows x64，独立于主程序的 Python 环境。
主程序、Python 环境和求解工具按组件管理。
启动器只管理自身安装的软件，不覆盖或接管已有便携版。

## 与主程序的关系

主程序仓库：https://github.com/DingBuDoa/Seedom

此项目独立开发、构建和发布，不包含主程序源码或运行库。
测试阶段使用独立安装目录和下载清单，不修改主程序现有更新入口。

## 目录

- `src/launcher.py`：启动器界面与页面交互。
- `docs/`：设计文档。
