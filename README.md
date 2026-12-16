# StarDebate ★ 辩之星

> 🤖 Built with Vibe-Coding (AI-assisted programming)

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![PyQt5](https://img.shields.io/badge/GUI-PyQt5-41CD52?logo=qt&logoColor=white)](https://www.riverbankcomputing.com/software/pyqt/)
[![License](https://img.shields.io/badge/License-GPL--3.0--only-red)](LICENSE)
[![AI](https://img.shields.io/badge/AI-Multi--Provider-4F46E5)](#-features)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows&logoColor=white)](#)
[![vibe-coding](https://img.shields.io/badge/Built%20with-Vibe--Coding-ff69b4)](#)

> A PyQt5-based desktop application for debate preparation and training, integrating AI analysis, mock cross-examination, speech writing, resource management, and more — covering the full debate preparation workflow.

> 🌐 [中文版](README.zh.md)

![Main Interface Screenshot](screenshots/main.png)

---

## ✨ Features

| Feature | Description |
|---------|-------------|
| 🧠 **Debate Framework** | Mind-map-style argument structuring with pro/con dual-perspective support |
| 📝 **Speech Editor** | Professional speech editing with paragraph management and keyword indexing |
| 🤖 **AI Speech Writing** | Generate first-speech drafts with one click via DeepSeek, Qwen, Kimi, Zhipu GLM or a custom OpenAI-compatible endpoint |
| 📊 **AI Analysis** | Deep analysis of debate materials, identifying argument strengths and logical flaws |
| ✍️ **AI Expand** | Automatically expand argument content based on existing points |
| 🌐 **WebAI & AI Switch** | Drive web-based AI chats through an embedded browser (optional, requires Chromium); pause every AI request with one click from the nav bar |
| ⚔️ **Mock Cross & Rebuttal** | AI-driven mock cross-examination and rebuttal training with real-time feedback |
| 📚 **Quick Quiz** | Multiple-choice quiz mode with instant scoring and answer explanations |
| 🏋️ **Argument & Rebuttal Practice** | Structured practice templates with AI scoring and improvement suggestions |
| 📋 **Reference Manager** | Centralized management of debate materials with categorization and search |
| 🔍 **Smart Search** | AI semantic + BM25 keyword retrieval over the material pool, with filter/sort controls and hit highlighting in the detail view |
| 📑 **Sticky Notes** | Floating notes for quick capture of ideas and key points |
| 🏆 **Tournament Manager** | Custom tournament formats, match scheduling, and built-in timer |
| 🔀 **Version Control** | Each debate project folder is its own git repository: auto snapshots after saving, manual milestones, soft restore, and push/pull to any HTTPS remote with an explicit fork decision. `project.manifest.json` records module paths and legacy aliases, so projects stay readable after being moved |
| 🔐 **.stardebate Encryption** | Double-layer encrypted file format (AES + user password) |
| 🔄 **Online Updates** | Automatic update detection and manifest-based differential download via GitHub Releases |
| 🩺 **Integrity Check** | Verify program files in one click and repair missing or corrupted ones from the manifest |
| 🧯 **Crash Diagnostics** | Crash window with a summary, tail-of-log analysis and fix hints, plus a one-click GitHub feedback link |
| 🔌 **Plugins & Extensions** | Install `.stp` plugins on demand; `.sep` extensions override files and support cascading uninstall |
| 💾 **Storage Manager** | Classified cache and data usage statistics with two cleanup levels |

---

## 🚀 Quick Start

### Option 1: Download Installer (Recommended)

Download the latest `StarDebate_vX.Y.Z_Setup.exe` from [GitHub Releases](https://github.com/Chapin-Y/StarDebate/releases), then double-click to install and run.

### Option 2: Run from Source

**Requirements**: Windows 10/11, Python 3.10+.

```bash
# 1. Clone the repository
git clone https://github.com/Chapin-Y/StarDebate.git
cd StarDebate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure API
#    No manual config copy is needed: on first launch the app creates user config in
#    %APPDATA%\StarDebate\config\ (config.json / api_config.json) from config/config.defaults.json.
#    Fill in your API key in Settings → API Configuration (DeepSeek by default; switch providers there)

# 4. Launch
python StarDebate.py
```

> **Note**: The source code layout is identical to the EXE distribution. The source build only runs on Windows.
>
> **Optional**: WebAI drives a real browser and needs Chromium — run `playwright install chromium` once after installing dependencies.

---

## 🏗 Project Structure

```
StarDebate/
├── StarDebate.py            # Launcher (LogService + QApplication + soft restart)
├── StarDebate_app.py        # Main application window (managers + mixins)
├── star_debate_log.py       # Independent logging process
├── components/              # Reusable UI components (7 groups)
│   ├── widgets/             # StarButton, title bar, cards, error cards, spin boxes, ...
│   ├── dialogs/             # General-purpose dialogs
│   ├── graphics/            # SVG renderer (theme-aware + LRU cache)
│   ├── theme/               # QSS generation, deferred styling, color bridging
│   ├── resources/           # Resource paths and icon loading
│   ├── undo/                # Undo/redo coordination
│   └── siui/                # PyQt-SiliconUI (embedded, modified, frozen)
├── workers/                 # Feature modules (organized into 8 domains)
│   ├── ai/                  # AI capabilities: analysis / control / expand / framework / structure / web
│   ├── authoring/           # Speech output: speech_editor / speech_writer / stardebate_format
│   ├── materials/           # Materials: material_pool / notes / ref_doc
│   ├── debate/              # Tournaments & practice: cross_examination / new_debate / tournament / training
│   ├── shell/               # Main-window shell: nav_bar / project_explorer / settings / shortcuts /
│   │                        #   star_debate / top_nav / welcome_guide
│   ├── extensibility/       # Third-party: extension_manager / plugin_manager / plugin_panel / stp_installer
│   ├── platform/            # Business-agnostic foundation: api_config_encrypt / app_config / changelog /
│   │                        #   common / crash_monitor / github / integrity / project_manifest /
│   │                        #   secure_store / startup_banner / storage / updater / version_control
│   └── diagnostics/         # Debugging & observability: debug_console
├── icon/                    # SVG icons
├── style/                   # QSS template-based theming system
│   ├── qss_templates/       # @key@ placeholder templates (46 files)
│   └── themes/              # Theme definitions (notion_dark / notion_light)
├── config/                  # User configuration and factory defaults (user data files gitignored)
├── plugin_manager/          # Plugin packaging / installation tools
├── tools/                   # Build & development tools
├── docs/                    # Developer documentation
└── custom_formats/          # Custom tournament formats (user data, gitignored)
```

---

## 🧰 Tech Stack

| Layer | Technology |
|-------|------------|
| GUI Framework | PyQt5 |
| UI Component Library | Native PyQt5 custom widgets + PyQt-Fluent-Widgets (settings pages) + [PyQt-SiliconUI](https://github.com/ChinaIceF/PyQt-SiliconUI) (embedded, modified, frozen) |
| AI Backend | DeepSeek / Qwen / Kimi / Zhipu GLM / custom (all OpenAI-compatible) |
| HTTP Client | requests (AI calls) + PyQt5.QtNetwork (updates and downloads) |
| Document Parsing | pdfplumber, python-docx, openpyxl, beautifulsoup4 |
| Document Export | reportlab (PDF), python-docx, markdown |
| File Encryption | cryptography (Fernet / AES-256-GCM) |
| Version Control | dulwich (pure Python git) |
| Browser Automation | playwright (WebAI, optional — requires Chromium) |
| Theming | QSS templates + theme.json |
| Packaging | PyInstaller + Inno Setup 6 |

---

## 📜 License & Acknowledgments

Copyright © 2026 Chapin-Y

This program is released under the **GNU General Public License v3.0 (GPL-3.0, version 3 only)**. The full license text is in [`LICENSE`](LICENSE); a bilingual summary and third-party compliance notes are in [`docs/dev-docs/dev-guide/LICENSE.md`](docs/dev-docs/dev-guide/LICENSE.md).

### Acknowledgments

- **PyQt5** — GUI framework, licensed under GPL-3.0.
- **PyQt-SiliconUI** — This project embeds a modified version of [PyQt-SiliconUI](https://github.com/ChinaIceF/PyQt-SiliconUI) (by ChinaIceF & rainzee wang) as its UI component library. The library is also licensed under GPL-3.0.
- **PyQt-Fluent-Widgets** — The settings interface is built on [PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets) (by zhiyiYo), also licensed under GPL-3.0.
- **DeepSeek** — AI analysis features powered by DeepSeek API.
- **Catppuccin** — Theme colors inspired by the [Catppuccin](https://github.com/catppuccin/catppuccin) community color palette.
- **Vibe-Coding** — The vast majority of this project's code was AI-assisted, created through human-AI collaboration.
