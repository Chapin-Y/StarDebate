"""manifest 差分下载器（v3.0 全量 ZIP + 成员级 HTTP Range 下载）。

设计（grill-me 定案 2026-11-28）：
- 发行物 = 全量 ZIP（干净项目目录 + 可选 boot EXE）+ manifest.json（各文件
  sha256/size/zoff/zsize，随 Release 附发）
- 客户端比对本地文件 sha256 → 仅对变更成员发起 HTTP Range 请求（GitHub
  Release 附件支持 Range，302 到 objects.githubusercontent.com 后透传）
- 三级降级链：① 成员级重试 2 次（staging 保留已下载成员）
              ② 自动切换：整包下载 ZIP 后按成员筛提取
              ③ 整包也失败 → 报错提示手动下载（由 manager 层处理）
- 下载层用后台 QThread + urllib.request（标准库，跟随重定向且透传 Range），
  避开 QNAM 异步信号网（见 github_checker 中 QNAM 回调崩溃教训）
- 首次安装场景：本地无文件 → 全部成员都要，自然覆盖
- 删除列表由 update_utils.compute_deleted_files 依据已安装 manifest 推导

本模块不含 Qt 网络代码；ManifestScanWorker / DiffDownloadWorker 均为 QThread，
通过信号与主线程通信（进度、结果），哈希扫描等 CPU 密集工作都在线程内完成。
"""

from __future__ import annotations

import os
import json
import time
import zlib
import struct
import hashlib
import logging
import urllib.request
import urllib.error

from PyQt5.QtCore import QThread, pyqtSignal

from .update_utils import (
    get_project_root,
    validate_full_manifest,
    compute_needed_files,
    compute_deleted_files,
    compute_sha256,
)

logger = logging.getLogger("StarDebate.updater.diff")

_USER_AGENT = "StarDebate-Updater/3.0"
_RANGE_MARGIN = 1024  # local header 文件名/extra 长度未知，Range 请求多取的余量
_MEMBER_RETRIES = 2   # 成员级重试次数（三级降级链第 1 级）
_LOCAL_HEADER_FMT = "<4s5H3I2H"  # PK\x03\x04 + 版本等 5 short + crc/csize/usize 3 uint + 文件名/extra 长度
_CHUNK_SIZE = 64 * 1024  # 流式读取块大小（决定进度上报的粒度）
_PROGRESS_INTERVAL = 0.1  # 下载进度节流：100ms 内最多发一次（与扫描进度一致）


class DiffError(Exception):
    """差分下载过程错误。"""


def _http_get(url: str, headers: dict | None = None, timeout: int = 60,
              progress_cb=None) -> bytes:
    """阻塞式 GET，返回响应体。urllib 自动跟随 302 并透传请求头。

    Args:
        progress_cb: 可选回调 ``progress_cb(received)``，在读取过程中逐块调用，
            received 为本次请求累计已读字节（含成员 local header 等前缀字节）。
            必须分块读：单个成员（如约 148 MB 的引导 EXE）占整包九成以上体积，
            用 resp.read() 一次读完会导致该成员传输期间一个进度都发不出去。
    """
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if progress_cb is None:
            return resp.read()
        buf = bytearray()
        received = 0
        while True:
            chunk = resp.read(_CHUNK_SIZE)
            if not chunk:
                break
            buf.extend(chunk)
            received += len(chunk)
            progress_cb(received)
        return bytes(buf)


def _extract_member_bytes(zip_data_head: bytes, zoff: int, zsize: int) -> bytes:
    """从 Range 拉回的字节段中解析 local header 并还原成员内容。

    Args:
        zip_data_head: 以 local header 开头（zoff 处）的字节段（含 _RANGE_MARGIN 余量）
        zoff: local header 在 ZIP 中的偏移
        zsize: 成员压缩后字节数
    """
    if len(zip_data_head) < 30:
        raise DiffError("Range 响应过短，无法解析 local header")
    signature, _ver, _flags, method, _mtime, _mdate, _crc, _csize, _usize, \
        fname_len, extra_len = struct.unpack(_LOCAL_HEADER_FMT, zip_data_head[:30])
    if signature != b"PK\x03\x04":
        raise DiffError(f"local header 签名错误: {signature!r}")
    data_start = 30 + fname_len + extra_len
    compressed = zip_data_head[data_start:data_start + zsize]
    if len(compressed) != zsize:
        raise DiffError(
            f"成员数据不完整 (期望 {zsize} B, 实得 {len(compressed)} B)")
    if method == 0:          # stored
        return compressed
    if method == 8:          # deflate
        return zlib.decompressobj(-15).decompress(compressed)
    raise DiffError(f"不支持的压缩方法: {method}")


def _download_member(url: str, entry: dict, timeout: int = 60,
                     progress_cb=None) -> bytes:
    """Range 下载单个成员并还原内容。

    progress_cb 透传给 _http_get，用于在成员传输过程中上报已收字节。
    """
    zoff = int(entry["zoff"])
    zsize = int(entry["zsize"])
    end = zoff + zsize + _RANGE_MARGIN - 1
    headers = {"User-Agent": _USER_AGENT, "Range": f"bytes={zoff}-{end}"}
    raw = _http_get(url, headers=headers, timeout=timeout,
                    progress_cb=progress_cb)
    if len(raw) < zsize:
        raise DiffError(
            f"Range 响应不完整 (期望 ≥{zsize} B, 实得 {len(raw)} B)")
    return _extract_member_bytes(raw, zoff, zsize)


class ManifestScanWorker(QThread):
    """阶段一：下载 manifest.json + 全量哈希本地文件 → 计算差分结果。

    在用户看到更新确认对话框之前运行，结果用于对话框的
    「需下载 X MB（完整包 Y MB，N 个文件变更）」信息行。
    """

    # 扫描完成: {"manifest":..., "release":..., "needed":[...], "needed_bytes":int,
    #            "deleted":[...], "total_files":int, "zip_size":int, "unchanged":int}
    scan_progress = pyqtSignal(int, int)   # (已哈希条目数, 待哈希条目总数)
    scan_finished = pyqtSignal(object)
    scan_failed = pyqtSignal(str)

    _PROGRESS_INTERVAL = 0.1   # 进度节流：100ms 内最多 emit 一次

    def __init__(self, release_info: dict, manifest_url: str, parent=None):
        super().__init__(parent)
        self._release_info = release_info
        self._manifest_url = manifest_url
        self._cancelled = False
        self._last_progress_at = 0.0

    def stop(self):
        self._cancelled = True

    def _emit_progress(self, done: int, total: int, force: bool = False) -> None:
        """时间节流发送扫描进度；force=True 无条件发送（首帧/末帧不丢）。"""
        now = time.monotonic()
        if not force and now - self._last_progress_at < self._PROGRESS_INTERVAL:
            return
        self._last_progress_at = now
        self.scan_progress.emit(done, total)

    def run(self):
        try:
            raw = _http_get(self._manifest_url, {"User-Agent": _USER_AGENT})
            manifest = json.loads(raw.decode("utf-8"))
        except Exception as e:
            self.scan_failed.emit(f"下载 manifest 失败: {e}")
            return
        if self._cancelled:
            return

        ok, err = validate_full_manifest(manifest)
        if not ok:
            self.scan_failed.emit(f"manifest 校验失败: {err}")
            return

        def on_hash_progress(done: int, total: int) -> None:
            # 首帧（done==0，先告知总数）与末帧（done==total）必须送达
            self._emit_progress(done, total, force=done in (0, total))

        try:
            diff = compute_needed_files(manifest, get_project_root(),
                                        on_hash_progress)
            deleted = compute_deleted_files(manifest, get_project_root())
        except Exception as e:
            logger.error("本地差异扫描失败", exc_info=True)
            self.scan_failed.emit(f"本地差异扫描失败: {e}")
            return

        self.scan_finished.emit({
            "manifest": manifest,
            "release": self._release_info,
            "needed": diff["needed"],
            "needed_bytes": diff["needed_bytes"],
            "unchanged": diff["unchanged_count"],
            "deleted": deleted,
            "total_files": len(manifest.get("files", [])),
            "zip_size": manifest.get("zip_size", 0),
        })


class DiffDownloadWorker(QThread):
    """阶段二：差分下载所需成员到暂存区（三级降级链）。

    成员写入 <staging>/new_files/<path>，下载时逐个校验 sha256，
    全部完成后由 manager 层执行校验 → 备份 → 覆盖 → 删除 → 软重启。
    """

    # 单成员完成 (path, index, total)
    member_done = pyqtSignal(str, int, int)
    # 整体进度 (received_bytes, total_bytes, current_path)
    progress = pyqtSignal(int, int, str)
    # 降级通知（第 2 级：切换整包下载）: reason
    fallback_started = pyqtSignal(str)
    # 全部成员就绪: staged_files 列表（staging/new_files/ 下的相对路径）
    download_finished = pyqtSignal(object)
    # 不可恢复失败（第 3 级兜底由 manager 提示手动下载）
    download_failed = pyqtSignal(str)

    def __init__(self, manifest: dict, zip_url: str, needed: list,
                 staging_dir: str, parent=None):
        super().__init__(parent)
        self._manifest = manifest
        self._zip_url = zip_url
        self._needed = needed
        self._staging_dir = staging_dir
        self._cancelled = False

    def stop(self):
        """协作式取消：当前成员下载完（或失败）后停止。"""
        self._cancelled = True

    # ── 内部工具 ────────────────────────────────────────────────────

    def _new_files_root(self) -> str:
        return os.path.join(self._staging_dir, "new_files")

    def _save_member(self, rel_path: str, data: bytes) -> None:
        """把成员内容写入暂存区并校验 sha256。"""
        expected = next(
            (e["sha256"] for e in self._needed
             if e["path"] == rel_path), "")
        h = hashlib.sha256(data).hexdigest()
        if expected and h.lower() != expected.lower():
            raise DiffError(f"成员 sha256 不匹配: {rel_path}")
        dst = os.path.join(self._new_files_root(), rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
        with open(dst, "wb") as f:
            f.write(data)

    def _download_members_by_range(self) -> int:
        """第 1 级：逐成员 Range 下载。返回成功数，失败抛 DiffError。

        进度在成员传输过程中按块推进：total_bytes 为所有待下载成员的压缩字节
        总和，done_bytes 为已完成成员，成员内部按本次请求已收字节累加。
        只在成员完成时发进度，会让占据整包九成体积的成员（引导 EXE ≈ 148 MB）
        在整个传输期停住 0%，随后一次性跳到它的占比（约 92%）。
        """
        total = len(self._needed)
        total_bytes = sum(int(e.get("zsize", 0)) for e in self._needed)
        done_bytes = 0
        last_emit_at = 0.0
        high_water = 0          # 已上报字节高水位，保证重试时不回退

        def emit_progress(received: int, rel: str, force: bool = False) -> None:
            nonlocal last_emit_at, high_water
            now = time.monotonic()
            if not force and now - last_emit_at < _PROGRESS_INTERVAL:
                return
            received = max(high_water, min(received, total_bytes))
            if received <= high_water and not force:
                return
            last_emit_at = now
            high_water = received
            self.progress.emit(received, total_bytes, rel)

        for i, entry in enumerate(self._needed):
            if self._cancelled:
                raise DiffError("已取消")
            rel = entry["path"]
            zsize = int(entry.get("zsize", 0))
            base = done_bytes

            def on_chunk(recv: int, _base=base, _zsize=zsize, _rel=rel) -> None:
                # 响应体含 local header 与 _RANGE_MARGIN 余量，按 zsize 截断，
                # 避免单个成员把总进度顶过 100%
                emit_progress(_base + min(recv, _zsize), _rel)

            last_err: Exception | None = None
            for attempt in range(_MEMBER_RETRIES + 1):
                try:
                    data = _download_member(self._zip_url, entry,
                                            progress_cb=on_chunk)
                    self._save_member(rel, data)
                    last_err = None
                    break
                except Exception as e:
                    last_err = e
                    logger.warning(
                        "成员下载失败 (第 %d 次): %s: %s", attempt + 1, rel, e)
                    if attempt < _MEMBER_RETRIES:
                        time.sleep(1.5 * (attempt + 1))  # 线性退避
            if last_err is not None:
                raise DiffError(f"成员 {rel} 重试 {_MEMBER_RETRIES} 次仍失败: "
                                f"{last_err}")
            done_bytes += zsize
            self.member_done.emit(rel, i + 1, total)
            emit_progress(done_bytes, rel, force=True)   # 末帧不节流
        return total

    def _download_members_by_full_zip(self) -> int:
        """第 2 级兜底：整包下载 ZIP，仍按成员筛提取（exe 未变则不提取）。

        网络阶段按 received/zip_size 上报真实网络字节（0→100%）。提取阶段是
        本地解压，没有网络字节可报，只发 member_done；旧实现把单个成员的
        zsize 当成「累计已收字节」再当 received 抛出，会让进度条被钳在 100%
        且字节标签显示成 "141 MB/800" 这种无意义值。
        """
        fallback_path = os.path.join(self._staging_dir, "_full_fallback.zip")
        req = urllib.request.Request(self._zip_url,
                                     headers={"User-Agent": _USER_AGENT})
        total = int(self._manifest.get("zip_size", 0))
        received = 0
        last_emit_at = 0.0
        with urllib.request.urlopen(req, timeout=120) as resp, \
                open(fallback_path, "wb") as f:
            while True:
                if self._cancelled:
                    raise DiffError("已取消")
                chunk = resp.read(_CHUNK_SIZE)
                if not chunk:
                    break
                f.write(chunk)
                received += len(chunk)
                now = time.monotonic()
                if now - last_emit_at >= _PROGRESS_INTERVAL:
                    last_emit_at = now
                    self.progress.emit(received, total, "(整包下载)")
        # 末帧：保证 100% 与最终字节数送达
        self.progress.emit(received, total, "(整包下载)")

        total = len(self._needed)
        import zipfile
        with zipfile.ZipFile(fallback_path, "r") as zf:
            for i, entry in enumerate(self._needed):
                if self._cancelled:
                    raise DiffError("已取消")
                rel = entry["path"]
                with zf.open(rel) as src:
                    data = src.read()
                self._save_member(rel, data)
                self.member_done.emit(rel, i + 1, total)
        try:
            os.remove(fallback_path)
        except OSError:
            pass
        return total

    # ── 线程主体 ────────────────────────────────────────────────────

    def run(self):
        os.makedirs(self._new_files_root(), exist_ok=True)
        staged = []
        try:
            count = self._download_members_by_range()
        except DiffError as e:
            if self._cancelled:
                self.download_failed.emit("下载已取消")
                return
            logger.warning("差分下载切换整包兜底: %s", e)
            self.fallback_started.emit(str(e))
            try:
                count = self._download_members_by_full_zip()
            except Exception as e2:
                logger.error("整包兜底下载也失败", exc_info=True)
                self.download_failed.emit(
                    f"差分下载与整包兜底均失败: {e2}\n"
                    "请访问 GitHub Releases 页面手动下载全量 ZIP。")
                return

        for entry in self._needed:
            staged.append(entry["path"])
        logger.info("差分下载完成: %d 个成员已就绪于暂存区", count)
        self.download_finished.emit(staged)
