# StarDebate ★ 辩之星

> 🤖 基于 Vibe-Coding（AI 辅助编程）构建

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![PyQt5](https://img.shields.io/badge/GUI-PyQt5-41CD52?logo=qt&logoColor=white)](https://www.riverbankcomputing.com/software/pyqt/)
[![License](https://img.shields.io/badge/License-GPL--3.0--only-red)](LICENSE)
[![AI](https://img.shields.io/badge/AI-Multi--Provider-4F46E5)](#-功能概览)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows&logoColor=white)](#)
[![vibe-coding](https://img.shields.io/badge/Built%20with-Vibe--Coding-ff69b4)](#)

> 一款基于 PyQt5 的辩论辅助与训练桌面应用，集成 AI 分析、模拟训练、资料管理等功能，覆盖辩论备赛全流程。

> 🌐 [English](README.md)

![主界面截图](screenshots/main.png)

---

## ✨ 功能概览

| 功能 | 说明 |
|------|------|
| 🧠 **辩论框架** | 思维导图式的立论框架设计，支持正方/反方双视角 |
| 📝 **一辩稿编辑器** | 专业辩稿编辑界面，段落管理 + 词汇索引 |
| 🤖 **AI 写稿** | 接入 DeepSeek、通义千问、Kimi、智谱 GLM 或自定义兼容接口，一键生成一辩稿初稿 |
| 📊 **AI 分析** | 对辩论材料进行深度分析，识别论证强弱项与逻辑漏洞 |
| ✍️ **AI 扩写** | 基于已有论点自动扩展论证内容 |
| 🌐 **WebAI 与 AI 总开关** | 可用内置浏览器驱动网页版 AI（可选，需 Chromium）；导航栏一键暂停全部 AI 请求 |
| ⚔️ **模拟质询 & 接质** | AI 驱动的模拟质询与接质训练，实时反馈 |
| 📚 **快速刷题** | 选择题模式刷题，即时评分与解析 |
| 🏋️ **立论驳论练习** | 结构化练习模板，AI 评分并提供改进建议 |
| 📋 **资料稿管理** | 集中管理辩论素材与参考文献 |
| 🔍 **智能检索** | 资料池支持 AI 语义 + BM25 关键词双路检索，可按相关度 / 时间筛选排序，详情页定位并高亮命中段落 |
| 📑 **便签** | 浮动便签工具，随写随存 |
| 🏆 **赛程管理** | 自定义赛制编排、对阵管理、计时 |
| 🔀 **版本管理** | 辩论项目文件夹本身就是 git 仓库：保存后自动存档、手动里程碑、软恢复，可推拉任意 HTTPS 远程，分叉时由你选择。`project.manifest.json` 记录各模块路径与旧命名别名，项目搬家后仍能正常打开 |
| 🔐 **.stardebate 加密** | 双层加密文件格式（AES + 用户密码） |
| 🔄 **在线更新** | 基于 GitHub Releases 的自动检测与 manifest 差分下载 |
| 🩺 **完整性检查** | 一键校验程序文件，缺失或损坏时按清单差分修复 |
| 🧯 **崩溃诊断** | 崩溃窗口给出概要、日志末尾分析与处理指引，并可一键跳转 GitHub 反馈 |
| 🔌 **插件与扩展包** | 插件 `.stp` 按需安装，扩展包 `.sep` 以文件覆盖生效并可级联卸载 |
| 💾 **存储管理** | 分类统计缓存与数据占用，提供两档清理 |

---

## 🚀 快速开始

### 方式一：下载安装包（推荐）

从 [GitHub Releases](https://github.com/Chapin-Y/StarDebate/releases) 下载最新版 `StarDebate_vX.Y.Z_Setup.exe`，双击安装即可运行。

### 方式二：源码运行

**系统要求**：Windows 10/11，Python 3.10+。

```bash
# 1. 克隆仓库
git clone https://github.com/Chapin-Y/StarDebate.git
cd StarDebate

# 2. 安装依赖
pip install -r requirements.txt

# 3. 配置 API
#    将 config/config.example.json 复制为 config/config.json
#    将 config/api_config.example.json 复制为 config/api_config.json
#    在 api_config.json 中填入 API Key（默认 DeepSeek，也可在 设置 → API 配置 切换服务商）

# 4. 启动
python StarDebate.py
```

> **注意**：源码版与 EXE 版文件布局完全一致，源码运行目前仅支持 Windows。
>
> **可选**：WebAI 需要真实浏览器，安装依赖后执行一次 `playwright install chromium`。

---

## 🏗 项目结构

```
StarDebate/
├── StarDebate.py            # 启动器（LogService + QApplication + 软重启）
├── StarDebate_app.py        # 主应用窗口（管理器实例化 + Mixin 组合）
├── star_debate_log.py       # 独立日志进程
├── components/              # 通用 UI 组件（按主题分 7 组）
│   ├── widgets/             # StarButton、标题栏、卡片、错误卡、SpinBox 等控件
│   ├── dialogs/             # 通用弹窗
│   ├── graphics/            # SVG 渲染器（主题跟随 + LRU 缓存）
│   ├── theme/               # QSS 生成、延迟样式与色值桥接
│   ├── resources/           # 资源路径与图标加载
│   ├── undo/                # 撤销/重做协调
│   └── siui/                # PyQt-SiliconUI（内嵌修改版，冻结）
├── workers/                 # 功能模块（按 8 个领域分层）
│   ├── ai/                  # AI 能力：analysis / control / expand / framework / structure / web
│   ├── authoring/           # 稿件产出：speech_editor / speech_writer / stardebate_format
│   ├── materials/           # 素材沉淀：material_pool / notes / ref_doc
│   ├── debate/              # 赛事与对练：cross_examination / new_debate / tournament / training
│   ├── shell/               # 主窗口外壳：nav_bar / project_explorer / settings / shortcuts /
│   │                        #   star_debate / top_nav / welcome_guide
│   ├── extensibility/       # 第三方能力：extension_manager / plugin_manager / plugin_panel / stp_installer
│   ├── platform/            # 与业务无关的底座：api_config_encrypt / app_config / changelog /
│   │                        #   common / crash_monitor / github / integrity / project_manifest /
│   │                        #   secure_store / startup_banner / storage / updater / version_control
│   └── diagnostics/         # 调试与观测：debug_console
├── icon/                    # SVG 图标
├── style/                   # QSS 模板化主题系统
│   ├── qss_templates/       # @key@ 占位符模板（46 个）
│   └── themes/              # 主题定义（notion_dark / notion_light）
├── config/                  # 用户配置与出厂默认（用户数据文件 gitignored）
├── plugin_manager/          # 插件打包/安装工具
├── tools/                   # 构建与开发工具
├── docs/                    # 开发文档
└── custom_formats/          # 自定义赛制 JSON（用户数据，gitignored）
```

---

## 🧰 技术栈

| 层 | 技术 |
|----|------|
| GUI 框架 | PyQt5 |
| UI 组件库 | 原生 PyQt5 自绘组件 + PyQt-Fluent-Widgets（设置页）+ [PyQt-SiliconUI](https://github.com/ChinaIceF/PyQt-SiliconUI)（内嵌修改版，冻结） |
| AI 接口 | DeepSeek / 通义千问 / Kimi / 智谱 GLM / 自定义（均按 OpenAI 兼容格式） |
| HTTP 客户端 | requests（AI 调用）+ PyQt5.QtNetwork（更新与下载） |
| 文档解析 | pdfplumber, python-docx, openpyxl, beautifulsoup4 |
| 文档导出 | reportlab（PDF）, python-docx, markdown |
| 文件加密 | cryptography (Fernet / AES-256-GCM) |
| 版本控制 | dulwich（纯 Python git） |
| 浏览器自动化 | playwright（WebAI，可选，需 Chromium） |
| 主题系统 | QSS 模板 + theme.json |
| 打包工具 | PyInstaller + Inno Setup 6 |

---

## 📜 许可与致谢

Copyright © 2026 Chapin-Y

本程序基于 **GNU General Public License v3.0 (GPL-3.0，仅第三版)** 发布。完整许可文本见仓库根目录 [`LICENSE`](LICENSE)；中英双语摘要与第三方合规说明见 [`docs/dev-docs/dev-guide/LICENSE.md`](docs/dev-docs/dev-guide/LICENSE.md)。

### 致谢

- **PyQt5** — GUI 框架，基于 GPL-3.0 许可。
- **PyQt-SiliconUI** — 本项目内嵌了 [PyQt-SiliconUI](https://github.com/ChinaIceF/PyQt-SiliconUI)（作者：ChinaIceF、rainzee wang）作为 UI 组件库，并在其基础上进行了修改和适配。该库同样基于 GPL-3.0 许可。
- **PyQt-Fluent-Widgets** — 设置界面基于 [PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets)（作者：zhiyiYo）构建，该库同样基于 GPL-3.0 许可。
- **DeepSeek** — AI 分析功能调用 DeepSeek API。
- **Catppuccin** — 主题配色参考 [Catppuccin](https://github.com/catppuccin/catppuccin) 社区配色方案。
- **Vibe-Coding** — 本项目绝大部分代码由 AI 辅助生成，是人类与 AI 协作的实践产物。
