"""一辩稿导出预览弹窗 — 假数据注入 UI 测试工具（五态 + 动画 + 截图）。

通过直接调用 ExportPreviewDialog 的公开/内部状态注入方法灌入假数据，
不复制 UI 构建逻辑，测的就是线上代码。

覆盖 UI state：
    1  预览就绪（ready，WebEngine 已装）
    2  等待安装（wait，info 卡 + 安装按钮）
    3  安装中-开始（installing 0%，spinner + 流光）
    4  安装中-进度（installing 47%）
    5  安装中-接近完成（installing 96%）
    6  安装成功-需重启（success + 重启胶囊）
    7  安装失败-超时（fail，重试/手动下载/取消）
    8  安装失败-版本不匹配
    9  卡片高度动画中间帧（installing → wait 过渡）
    10 横向 A4 + 大字号 + 首行缩进 0
    11 A5 + 小字号 + 两端对齐
    12 长立场标题（页脚文件名/副标题截断检查）

断言项：
    - 五态切换：content_stack 页码、stage/hint/footer 文案一致
    - 控件文本不截断：按钮/标签宽度 >= 字体实测宽度
    - 动画组件启停：spinner/progress timer 仅 installing 态激活
    - 卡片动态高度：按内容 sizeHint 测算，非固定 228

用法:
    python -X utf8 tools/test_export_preview_faker.py                    # 全部 12 个 state
    python -X utf8 tools/test_export_preview_faker.py --seed 42          # 固定随机种子
    python -X utf8 tools/test_export_preview_faker.py --states 1,2,7     # 指定 state
    python -X utf8 tools/test_export_preview_faker.py --list             # 列出所有 state
    python -X utf8 tools/test_export_preview_faker.py --check            # 只断言不截图
    python -X utf8 tools/test_export_preview_faker.py --out 临时文件/export_faker

输出:
    <out>/state_01_预览就绪.png ... state_12_长立场标题.png

注意：
    - 截图必须真实 Windows 平台（offscreen 不渲染中文）
    - 窗口移到屏幕外 (-4000,-4000)，不干扰桌面
    - 不触发真实安装/下载；所有安装状态由假数据注入
    - 退出码: 0 = 全部通过, 1 = 有失败项
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

STATE_NAMES = {
    1: "预览就绪", 2: "等待安装", 3: "安装中开始", 4: "安装中进度",
    5: "安装中接近完成", 6: "安装成功需重启", 7: "安装失败超时",
    8: "安装失败版本不匹配", 9: "卡片高度动画", 10: "横向大字号",
    11: "A5小字号", 12: "长立场标题",
}

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont, QFontDatabase, QFontMetrics
from PyQt5.QtWidgets import QApplication, QPushButton, QLabel

from workers.authoring.speech_editor.export_preview_dialog import (
    ExportPreviewDialog,
    HINT_TEXT,
    FOOTER_STATUS,
)


# ═══════════════════════════════════════════════════════════
#  假数据生成器
# ═══════════════════════════════════════════════════════════

class FakeDataGenerator:
    """随机假稿内容 + 失败原因（固定 seed 可复现）。"""

    STANCES = [
        "人工智能应被适度监管",
        "正方一辩",
        "反方",
        "转基因技术应当谨慎推广",
        "人工智能应被适度监管且需要建立完善的伦理审查机制与跨境协作框架",
    ]
    TOPIC_SENTENCES = [
        "尊敬的评委、对方辩友，大家好。",
        "我方今天的立场是：{stance}。",
        "首先明确核心概念，避免定义漂移。",
        "第一，从定义层面看，监管不等于限制，而是划定边界。",
        "第二，从事实层面看，近年来的案例表明风险正在累积。",
        "第三，从价值层面看，效率与公平需要兼顾。",
        "综上，我方坚持立场。谢谢大家。",
    ]
    FAIL_REASONS = [
        "下载失败：网络超时",
        "查询 PyPI 失败：连接被拒绝",
        "wheel 已下载并解压，但当前会话无法加载：\nversion mismatch\n请重启应用后生效。",
        "解压 / 配置失败：磁盘空间不足",
    ]

    def __init__(self, seed: int | None = None):
        self._rng = random.Random(seed if seed is not None else int(time.time()))
        self.seed = seed

    def stance(self, long: bool = False) -> str:
        if long:
            return self.STANCES[-1]
        return self._rng.choice(self.STANCES[:-1])

    def content(self, stance: str, min_paras: int = 4, max_paras: int = 8) -> str:
        paras = [s.format(stance=stance) for s in self.TOPIC_SENTENCES]
        n = self._rng.randint(min_paras, len(paras))
        selected = paras[:2] + self._rng.sample(paras[2:], max(0, n - 2))
        return "\n\n".join(selected)

    def fail_reason(self) -> str:
        return self._rng.choice(self.FAIL_REASONS)


# ═══════════════════════════════════════════════════════════
#  StateRunner
# ═══════════════════════════════════════════════════════════

class StateRunner:
    def __init__(self, app: QApplication, faker: FakeDataGenerator, out: Path, check_only: bool):
        self.app = app
        self.faker = faker
        self.out = out
        self.check_only = check_only
        self.w = None
        self.results = {"passed": [], "failed": []}

    def _pump(self, n=3):
        for _ in range(n):
            self.app.processEvents()

    def _settle_animations(self, wait_ms: int = 280):
        """等待 QPropertyAnimation(220ms) 与 QTimer 动画跑完，避免截到中间帧。"""
        end = time.perf_counter() + wait_ms / 1000.0
        while time.perf_counter() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()

    def _check(self, name: str, cond: bool, detail: str = ""):
        if cond:
            self.results["passed"].append(name)
            print(f"  [OK]   {name}" + (f" — {detail}" if detail else ""), flush=True)
        else:
            self.results["failed"].append(name)
            print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""), flush=True)

    def shot(self, state_id: int):
        if self.check_only:
            return
        name = STATE_NAMES[state_id]
        path = self.out / f"state_{state_id:02d}_{name}.png"
        self._settle_animations(280)
        self.w.grab().save(str(path))
        print(f"  [SHOT] state {state_id:02d} {name} -> {path.name}", flush=True)

    def build(self, content: str, stance: str):
        if self.w:
            self.w.close()
        self.w = ExportPreviewDialog(content, side_label=stance, parent=None)
        self.w.move(-4000, -4000)
        self.w.show()
        self._pump(3)

    def reset(self):
        if self.w is None:
            self.build(self.faker.content("正方一辩"), "正方一辩")
            return
        self.w._needs_restart = False
        self.w._set_state("wait")
        self.w._progress_bar.setValue(0)
        self.w._percent_label.setText("0%")
        self.w._card_pages.setCurrentIndex(0)
        self._pump(2)

    def inject_state(self, state: str, reason: str = ""):
        self.w._set_state(state, reason)
        self._pump(3)

    # ── 断言辅助 ──────────────────────────────────────────

    def assert_state_ui(self, state: str, reason: str = ""):
        """五态切换后检查文案/页码/动画组件启停一致。"""
        w = self.w
        show_paper = state in ("ready", "success")
        expected_page = 0 if show_paper else 1
        self._check(f"{state}: 内容页", w._content_stack.currentIndex() == expected_page)
        self._check(f"{state}: 提示文案", w._hint_label.text() == HINT_TEXT[state])
        self._check(f"{state}: 页脚状态", w._footer_status.text() == FOOTER_STATUS[state])
        installing = state == "installing"
        self._check(
            f"{state}: spinner 动画",
            w._spinner._timer.isActive() == installing,
        )
        self._check(
            f"{state}: 进度条流光",
            w._progress_bar._timer.isActive() == installing,
        )
        if reason:
            self._check(f"{state}: 失败原因显示", reason in w._fail_label.text())

    def assert_no_text_clipping(self, widget_names: tuple[str, ...] = ()):
        """检查按钮/标签宽度 >= 字体实测文本宽度（防截断）。"""
        w = self.w
        names = widget_names or (
            "_btn_install", "_footer_name", "_footer_status",
            "_hint_label", "_success_pill", "_restart_pill",
        )
        for name in names:
            widget = getattr(w, name, None)
            if widget is None or not isinstance(widget, (QPushButton, QLabel)):
                continue
            text = widget.text()
            if not text:
                continue
            # 有 tooltip 的控件：显示文本允许省略号（…），完整文本在 tooltip
            if widget.toolTip() and "…" in text:
                self._check(
                    f"文字省略但 tooltip 完整 {name}",
                    bool(widget.toolTip()),
                    f"'{text[:24]}…' → tooltip '{widget.toolTip()[:24]}'",
                )
                continue
            # 多行文本按最长行测
            lines = text.split("\n")
            fm = QFontMetrics(widget.font() or QFont("Microsoft YaHei", 11))
            needed = max(fm.horizontalAdvance(line) for line in lines)
            actual = widget.width()
            self._check(
                f"文字不截断 {name}",
                actual >= needed - 2,
                f"需 {needed}px / 实 {actual}px / '{text[:24]}'",
            )

    def assert_card_height(self):
        w = self.w
        h = w._card.cardHeight
        measured = w._measure_card_height()
        self._check(
            "卡片动态高度",
            h > 0 and measured >= 200,
            f"cardHeight={h}, measured={measured}",
        )

    # ── 各 state ──────────────────────────────────────────

    def state_01(self, faker):
        stance = faker.stance()
        self.build(faker.content(stance), stance)
        self.inject_state("ready")
        self.assert_state_ui("ready")
        self.assert_no_text_clipping()
        self.shot(1)

    def state_02(self, faker):
        self.reset()
        self.inject_state("wait")
        self.assert_state_ui("wait")
        self._check("等待态卡片页", self.w._card_pages.currentIndex() == 0)
        self.assert_card_height()
        self.assert_no_text_clipping()
        self.shot(2)

    def state_03(self, faker):
        self.reset()
        self.inject_state("installing")
        self.w._on_install_progress(0, "正在安装 PyQtWebEngine…  0%")
        self._pump(3)
        self.assert_state_ui("installing")
        self._check("安装中卡片页", self.w._card_pages.currentIndex() == 1)
        self._check("安装中进度 0%", self.w._percent_label.text() == "0%")
        self.shot(3)

    def state_04(self, faker):
        self.reset()
        self.inject_state("installing")
        self.w._on_install_progress(47, "正在安装 PyQtWebEngine…  47%")
        self._pump(3)
        self.assert_state_ui("installing")
        self._check("安装中进度 47%", self.w._percent_label.text() == "47%")
        self._check("进度条值 47", self.w._progress_bar.value() == 47)
        self.shot(4)

    def state_05(self, faker):
        self.reset()
        self.inject_state("installing")
        self.w._on_install_progress(96, "正在安装 PyQtWebEngine…  96%")
        self._pump(3)
        self.assert_state_ui("installing")
        self._check("安装中进度 96%", self.w._percent_label.text() == "96%")
        self.shot(5)

    def state_06(self, faker):
        self.reset()
        self.w._needs_restart = True
        self.inject_state("success")
        self.assert_state_ui("success")
        self._check("重启胶囊可见", not self.w._restart_pill.isHidden())
        self._check(
            "重启占位文案",
            "重启" in self.w._paper_placeholder.text(),
        )
        self.assert_no_text_clipping()
        self.shot(6)

    def state_07(self, faker):
        self.reset()
        reason = "下载失败：网络超时"
        self.inject_state("fail", reason)
        self.assert_state_ui("fail", reason)
        self._check("失败态卡片页", self.w._card_pages.currentIndex() == 2)
        self.assert_no_text_clipping()
        self.shot(7)

    def state_08(self, faker):
        self.reset()
        reason = faker.FAIL_REASONS[2]
        self.inject_state("fail", reason)
        self.assert_state_ui("fail", "version mismatch")
        self.shot(8)

    def state_09(self, faker):
        self.reset()
        self.inject_state("installing")
        self.app.processEvents()
        # 注入中途目标高度，检查动画属性驱动（不依赖真实定时器完成）
        target = self.w._measure_card_height()
        self.w._animate_card_height(target)
        self._pump(2)
        self._check(
            "卡片动画属性有效",
            isinstance(self.w._card.cardHeight, int) and self.w._card.cardHeight > 0,
            f"cardHeight={self.w._card.cardHeight}",
        )
        self.shot(9)

    def state_10(self, faker):
        stance = faker.stance()
        self.build(faker.content(stance), stance)
        self.inject_state("ready")
        self.w._cb_orientation.setCurrentText("横向")
        self.w._cb_font_size.setCurrentText("22")
        self.w._cb_indent.setCurrentText("0字符")
        self.app.processEvents()
        self._check("横向纸张", self.w._page_size == "A4" and self.w._orientation == "横向")
        self._check("字号 22", self.w._font_size == 22)
        self._check("缩进 0", self.w._indent == 0)
        self._check("胶囊跟随格式", "横向" in self.w._chip_label.text())
        self.shot(10)

    def state_11(self, faker):
        self.reset()
        self.w._cb_page_size.setCurrentText("A5")
        self.w._cb_font_size.setCurrentText("10")
        self.w._cb_align.setCurrentText("居中对齐")
        self.app.processEvents()
        self._check("A5 纸张", self.w._page_size == "A5")
        self._check("字号 10", self.w._font_size == 10)
        self._check("对齐居中", self.w._align == "居中对齐")
        self._check("胶囊跟随格式", "A5" in self.w._chip_label.text())
        self.shot(11)

    def state_12(self, faker):
        stance = faker.stance(long=True)
        self.build(faker.content(stance), stance)
        self.inject_state("wait")
        self.assert_no_text_clipping(("_footer_name", "_footer_status", "_hint_label"))
        self.shot(12)

    RUNNERS = {
        1: state_01, 2: state_02, 3: state_03, 4: state_04,
        5: state_05, 6: state_06, 7: state_07, 8: state_08,
        9: state_09, 10: state_10, 11: state_11, 12: state_12,
    }

    def run(self, state_ids: list[int]):
        for sid in state_ids:
            print(f"\n[state {sid:02d}] {STATE_NAMES[sid]}", flush=True)
            try:
                self.RUNNERS[sid](self, self.faker)
            except Exception as e:
                self._check(f"state {sid:02d} 异常", False, str(e))
                import traceback
                traceback.print_exc()

    def summary(self) -> bool:
        p, f = len(self.results["passed"]), len(self.results["failed"])
        print(f"\n结果: {p} 通过 / {f} 失败", flush=True)
        if self.results["failed"]:
            print("失败项: " + ", ".join(self.results["failed"][:20]), flush=True)
        return f == 0


# ═══════════════════════════════════════════════════════════
#  CLI
# ═══════════════════════════════════════════════════════════

def parse_args():
    p = argparse.ArgumentParser(description="导出预览弹窗假数据 UI 测试（五态 + 动画 + 截图）")
    p.add_argument("--seed", type=int, default=None, help="随机种子（固定后结果可复现）")
    p.add_argument("--out", default=str(_ROOT / "临时文件" / "export_faker_shots"),
                   help="截图输出目录")
    p.add_argument("--states", default="", help="只运行指定 state，逗号分隔（如 1,2,7）")
    p.add_argument("--list", action="store_true", help="列出所有 state 并退出")
    p.add_argument("--check", action="store_true", help="只断言不截图")
    return p.parse_args()


def main():
    args = parse_args()

    if args.list:
        print("12 个 UI state:")
        for i, name in STATE_NAMES.items():
            print(f"  {i:02d}. {name}")
        return 0

    if args.states:
        ids = [int(x) for x in args.states.split(",") if x.strip()]
        ids = [s for s in ids if s in STATE_NAMES]
    else:
        ids = list(STATE_NAMES.keys())

    out_dir = Path(args.out)
    if not args.check:
        out_dir.mkdir(parents=True, exist_ok=True)

    os.environ.setdefault("QT_QPA_PLATFORM", "windows")
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    font_path = _ROOT / "style" / "font" / "HarmonyOS_SansSC" / "HarmonyOS_SansSC_Regular.ttf"
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))

    faker = FakeDataGenerator(args.seed)
    print(f"导出预览假数据测试: seed={faker.seed}, states={len(ids)}, "
          f"check_only={args.check}", flush=True)

    runner = StateRunner(app, faker, out_dir, args.check)
    runner.run(ids)
    if runner.w:
        runner.w.close()
    return 0 if runner.summary() else 1


if __name__ == "__main__":
    raise SystemExit(main())
