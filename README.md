# StarDebate ★ 辩之星

> 🤖 Built with Vibe-Coding (AI-assisted programming)

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![PyQt5](https://img.shields.io/badge/GUI-PyQt5-41CD52?logo=qt&logoColor=white)](https://www.riverbankcomputing.com/software/pyqt/)
[![License](https://img.shields.io/badge/License-GPL--3.0-red)](LICENSE)
[![AI](https://img.shields.io/badge/AI-DeepSeek-4F46E5)](https://deepseek.com)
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
| ⚔️ **Mock Cross & Rebuttal** | AI-driven mock cross-examination and rebuttal training with real-time feedback |
| 📚 **Quick Quiz** | Multiple-choice quiz mode with instant scoring and answer explanations |
| 🏋️ **Argument & Rebuttal Practice** | Structured practice templates with AI scoring and improvement suggestions |
| 📋 **Reference Manager** | Centralized management of debate materials with categorization and search |
| 📑 **Sticky Notes** | Floating notes for quick capture of ideas and key points |
| 🏆 **Tournament Manager** | Custom tournament formats, match scheduling, and built-in timer |
| 🔐 **.stardebate Encryption** | Double-layer encrypted file format (AES + user password) |
| 🔄 **Online Updates** | Automatic update detection and manifest-based differential download via GitHub Releases |
| 🩺 **Integrity Check** | Verify program files in one click and repair missing or corrupted ones from the manifest |
| 🔌 **Plugins & Extensions** | Install `.stp` plugins on demand; `.sep` extensions override files and support cascading uninstall |
| 💾 **Storage Manager** | Classified cache and data usage statistics with two cleanup levels |

---

## 🚀 Quick Start

### Option 1: Download Installer (Recommended)

Download the latest `StarDebate_vX.Y.Z_Setup.exe` from [GitHub Releases](https://github.com/Chapin-Y/StarDebate/releases), then double-click to install and run.

### Option 2: Run from Source

```bash
# 1. Clone the repository
git clone https://github.com/Chapin-Y/StarDebate.git
cd StarDebate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure API
#    Copy config/config.example.json to config/config.json
#    Copy config/api_config.example.json to config/api_config.json
#    Fill in your API key in api_config.json (DeepSeek by default; switch providers under Settings → API Configuration)

# 4. Launch
python StarDebate.py
```

> **Note**: The source code layout is identical to the EXE distribution. Running from source requires Python 3.10+.

---

## 🏗 Project Structure

```
StarDebate/
├── StarDebate.py            # Launcher (LogService + QApplication + soft restart)
├── StarDebate_app.py        # Main application window
├── star_debate_log.py       # Independent logging process
├── components/              # Reusable UI components (7 groups)
│   ├── widgets/             # StarButton, cards, error cards and other widgets
│   ├── dialogs/             # General-purpose dialogs
│   ├── graphics/            # SVG renderer (theme-aware + LRU cache)
│   ├── theme/               # QSS generation and color bridging
│   ├── resources/           # Resource paths and icon loading
│   ├── undo/                # Undo/redo coordination
│   └── siui/                # PyQt-SiliconUI (embedded, modified, frozen)
├── workers/                 # Feature modules (organized into 8 domains)
│   ├── ai/                  # AI capabilities: analysis / expand / framework / structure / web / control
│   ├── authoring/           # Speech output: speech_editor / speech_writer / stardebate_format
│   ├── materials/           # Materials: material_pool / notes / ref_doc
│   ├── debate/              # Tournaments & practice: new_debate / tournament / training / cross_examination
│   ├── shell/               # Main-window shell: star_debate / nav_bar / top_nav / settings / shortcuts / project_explorer / welcome_guide
│   ├── extensibility/       # Third-party: plugin_manager / extension_manager / stp_installer / plugin_panel
│   ├── platform/            # Business-agnostic foundation: app_config / storage / updater / changelog / integrity / crash_monitor / startup_banner
│   └── diagnostics/         # Debugging & observability: debug_console
├── icon/                    # SVG icons
├── style/                   # QSS template-based theming system
│   ├── qss_templates/       # @key@ placeholder templates (38 files)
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
| Document Parsing | pdfplumber, python-docx, openpyxl, beautifulsoup4 |
| File Encryption | cryptography (Fernet / AES-256-GCM) |
| Version Control | dulwich (pure Python git) |
| Network Requests | PyQt5.QtNetwork (QNetworkAccessManager) |
| Theming | QSS templates + theme.json |
| Packaging | PyInstaller + Inno Setup 6 |

---

## 📜 License & Acknowledgments

Copyright © 2026 Chapin-Y

This program is released under the **GNU General Public License v3 (GPL-3.0)**. See [`docs/dev-docs/dev-guide/LICENSE.md`](docs/dev-docs/dev-guide/LICENSE.md) for the full license text.

### Acknowledgments

- **PyQt-SiliconUI** — This project embeds a modified version of [PyQt-SiliconUI](https://github.com/ChinaIceF/PyQt-SiliconUI) (by ChinaIceF & rainzee wang) as its UI component library. The library is also licensed under GPL-3.0.
- **PyQt-Fluent-Widgets** — The settings interface is built on [PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets) (by zhiyiYo), also licensed under GPL-3.0.
- **DeepSeek** — AI analysis features powered by DeepSeek API.
- **Catppuccin** — Theme colors inspired by the [Catppuccin](https://github.com/catppuccin/catppuccin) community color palette.
- **Vibe-Coding** — The vast majority of this project's code was AI-assisted, created through human-AI collaboration.
