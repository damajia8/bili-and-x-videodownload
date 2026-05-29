"""
视频解析与下载核心模块

依赖: yt-dlp (唯一解析/下载引擎), ffmpeg (音视频合并)
安全约束:
  - Bilibili 解析完全依赖 yt-dlp, 不实现任何自定义反爬或解析逻辑
  - X 平台仅支持公开可访问视频, 不支持 cookie / 登录态
  - 解析失败时: 不绕过、不重试、不 fallback, 仅返回明确错误提示
"""

from __future__ import annotations

import os
import glob
from typing import Any, Callable, Dict, List, Optional

import yt_dlp


# ──────────────────────────────────────────────
# 类型别名
# ──────────────────────────────────────────────

ProgressCallback = Callable[[Dict[str, Any]], None]

FormatInfo = Dict[str, Any]    # yt-dlp 原生 format 字典
VideoInfo = Dict[str, Any]     # parse_video 返回值
DownloadResult = Dict[str, Any]  # download_video 返回值


# ──────────────────────────────────────────────
# 内部工具
# ──────────────────────────────────────────────

def _build_ydl_opts(
    extra: Optional[Dict[str, Any]] = None,
    *,
    use_cookies: bool = False,
) -> Dict[str, Any]:
    """构造 yt-dlp 选项基础模板。

    use_cookies=True 时从 Chrome 浏览器提取 cookie (用户显式授权)。
    默认关闭, 不自动使用任何登录态。
    """
    # Cookie 文件路径 (backend/ 目录下)
    _cookies_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt")
    _has_cookies = os.path.exists(_cookies_file)

    base: Dict[str, Any] = {
        "username": None,
        "password": None,
        # 网络
        "socket_timeout": 300,
        "retries": 0,
        # 断点续传 & 分片重试 (网络不稳定时有用)
        "continuedl": True,
        "fragment_retries": 3,
        # 基础请求头
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9",
        },
        # Cookie: 优先 cookies.txt, 其次 Chrome 浏览器
        "cookiefile": _cookies_file if use_cookies and _has_cookies else None,
        "cookiesfrombrowser": ("chrome",) if use_cookies and not _has_cookies else None,
        # 输出
        # ffmpeg 路径 (项目根目录下)
        "ffmpeg_location": os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "ffmpeg.exe")),
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": False,
        "no_color": True,
    }
    if extra:
        base.update(extra)
    return base


def _classify_error(e: yt_dlp.utils.DownloadError) -> str:
    """将 yt-dlp 异常归类为用户可读的错误信息。

    不做绕过 / fallback, 仅返回描述性字符串。
    """
    msg = str(e).lower()

    if "unable to extract" in msg or "unsupported url" in msg or "not a valid url" in msg:
        return "不支持的链接格式, 请检查 URL 是否正确"
    if "video unavailable" in msg or "video has been removed" in msg:
        return "视频不可用或已被删除"
    if "private video" in msg or "login" in msg or "members-only" in msg:
        return "该视频为私享/会员内容, 本项目不支持登录访问"
    if "copyright" in msg or "blocked" in msg or "geo" in msg:
        return "视频因版权或地区限制不可访问"
    if "timeout" in msg or "timed out" in msg or "connection" in msg:
        return "网络请求超时, 请检查链接是否可访问"
    if "rate" in msg or "too many" in msg:
        return "请求过于频繁, 请稍后再试"
    if "412" in msg or "precondition" in msg:
        return "平台反爬限制, 该链接暂不支持解析 (勾选 Cookie 或换链接试试)"
    if "dpapi" in msg or "decrypt" in msg:
        return "Chrome Cookie 解密失败, 请关闭 Chrome 后重试, 或用扩展导出 cookie 文件"
    # 兜底: 返回原始错误信息末尾 (截断)
    return f"解析失败: {str(e)[:200]}"


# ──────────────────────────────────────────────
# 临时文件清理
# ──────────────────────────────────────────────

_TEMP_PATTERNS = ["*.ytdl", "*.part-Frag*", "*.f*.mp4"]


def _cleanup_tempfiles(output_dir: str) -> None:
    """删除 yt-dlp / ffmpeg 残留的临时文件。

    下载失败或被取消后清理:
      - *.part        (未完成下载的分片)
      - *.ytdl        (yt-dlp 元数据缓存)
      - *.part-Frag*  (DASH 分片)
      - *.f*.mp4      (ffmpeg 中间合并文件)
    """
    if not os.path.isdir(output_dir):
        return
    for pattern in _TEMP_PATTERNS:
        full_pattern = os.path.join(output_dir, pattern)
        for f in glob.glob(full_pattern):
            try:
                os.remove(f)
            except OSError:
                pass  # 忽略权限错误, 不阻塞


# ──────────────────────────────────────────────
# 公开 API
# ──────────────────────────────────────────────

def parse_video(url: str, use_cookies: bool = False) -> VideoInfo:
    """解析视频链接, 提取元信息 (不下载)。

    Args:
        url: 视频页面链接 (支持 X / Bilibili, 以及 yt-dlp 支持的所有平台)

    Returns:
        {
            "success": True,
            "title": str,
            "duration": int | None,          # 秒
            "thumbnail": str | None,
            "formats": [                      # 可选清晰度列表
                {
                    "format_id": str,
                    "resolution": str,         # e.g. "1920x1080"
                    "ext": str,                # e.g. "mp4"
                    "filesize": int | None,
                    "note": str,               # e.g. "1080p"
                },
                ...
            ],
        }

        失败时返回:
        {
            "success": False,
            "error": str,
        }
    """
    opts = _build_ydl_opts({
        "extract_flat": False,
        "skip_download": True,
        "writesubtitles": False,
        "writeautomaticsub": False,
    }, use_cookies=use_cookies)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as e:
        return {
            "success": False,
            "error": _classify_error(e),
        }
    except Exception as e:
        return {
            "success": False,
            "error": f"解析失败: {str(e)[:200]}",
        }

    if info is None:
        return {
            "success": False,
            "error": "无法获取视频信息, 请检查链接是否有效",
        }

    # 提取格式列表
    formats: List[FormatInfo] = []
    raw_formats: List[Dict[str, Any]] = info.get("formats") or []

    for fmt in raw_formats:
        # 过滤掉纯音频格式 (只保留包含视频的, 或同时有视频+音频的)
        # yt-dlp format dict: vcodec='none' → 纯音频; acodec='none' → 纯视频
        vcodec = fmt.get("vcodec", "none")
        resolution = fmt.get("resolution") or ""
        height = fmt.get("height")

        if vcodec == "none" or not resolution:
            continue  # 跳过纯音频 / 无分辨率条目

        formats.append({
            "format_id": fmt.get("format_id", ""),
            "resolution": resolution,
            "ext": fmt.get("ext", ""),
            "filesize": fmt.get("filesize"),
            "tbr": fmt.get("tbr"),           # 总码率 (kbps)
            "fps": fmt.get("fps"),
            "note": fmt.get("format_note", ""),
            "height": height,
        })

    # 按高度降序排列 (高清晰度在前)
    formats.sort(key=lambda f: f.get("height") or 0, reverse=True)

    # 去重: 相同 resolution + ext 只保留码率最高的
    seen: set = set()
    deduped: List[FormatInfo] = []
    for f in formats:
        key = (f["resolution"], f["ext"])
        if key not in seen:
            seen.add(key)
            deduped.append(f)
    formats = deduped

    return {
        "success": True,
        "title": info.get("title", ""),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "webpage_url": info.get("webpage_url", url),
        "extractor": info.get("extractor_key", ""),
        "formats": formats,
    }


def download_video(
    url: str,
    output_dir: str,
    format_id: Optional[str] = None,
    progress_callback: Optional[ProgressCallback] = None,
    *,
    use_cookies: bool = False,
) -> DownloadResult:
    """下载视频到本地目录。

    使用最佳视频+音频组合, 由 ffmpeg 合并。
    支持通过 progress_callback 报告下载进度。

    Args:
        url: 视频链接
        output_dir: 输出目录 (绝对路径或相对路径)
        format_id: 指定清晰度 ID (来自 parse_video 返回的 formats),
                   为 None 时自动选择最佳质量
        progress_callback: 进度回调, 签名为 (status_dict) -> None
                           yt-dlp 原生的 progress_hooks 字典

    Returns:
        {
            "success": True,
            "filepath": str,          # 最终文件绝对路径
            "title": str,
        }

        失败:
        {
            "success": False,
            "error": str,
        }
    """
    # 确保输出目录存在
    os.makedirs(output_dir, exist_ok=True)

    # 输出模板: 目录/标题.扩展名
    outtmpl = os.path.join(output_dir, "%(title)s.%(ext)s")

    # 格式选择器 (最佳视频+音频, ffmpeg 合并)
    if format_id:
        fmt_sel = f"{format_id}+bestaudio/best"
    else:
        fmt_sel = "bestvideo+bestaudio/best"

    # 收集进度回调
    progress_hooks: List[ProgressCallback] = []
    if progress_callback:
        progress_hooks.append(progress_callback)

    opts = _build_ydl_opts({
        "format": fmt_sel,
        "outtmpl": outtmpl,
        "merge_output_format": "mp4",
        "progress_hooks": progress_hooks,
        "writesubtitles": False,
        "writeautomaticsub": False,
        "writethumbnail": False,
        "embedmetadata": False,
    }, use_cookies=use_cookies)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as e:
        _cleanup_tempfiles(output_dir)
        return {
            "success": False,
            "error": _classify_error(e),
        }
    except Exception as e:
        _cleanup_tempfiles(output_dir)
        return {
            "success": False,
            "error": f"下载失败: {str(e)[:200]}",
        }

    if info is None:
        _cleanup_tempfiles(output_dir)
        return {
            "success": False,
            "error": "下载失败: 无法获取视频信息",
        }

    # 获取最终文件路径 (优先 glob 实际文件, ffmpeg 合并后中间文件会被删除)
    filepath: str = ""
    if output_dir:
        candidates = glob.glob(os.path.join(output_dir, "*.mp4"))
        if candidates:
            filepath = max(candidates, key=os.path.getmtime)

    if not filepath:
        requested_downloads = info.get("requested_downloads") or []
        for rd in reversed(requested_downloads):
            fp = rd.get("filepath", "")
            if fp and os.path.exists(fp):
                filepath = fp
                break

    if not filepath:
        filepath = info.get("filepath", "") or info.get("_filename", "")
        if filepath and not os.path.exists(filepath):
            filepath = ""

    if not filepath:
        title = info.get("title", "")
        if title and output_dir:
            filepath = os.path.join(output_dir, f"{yt_dlp.utils.sanitize_filename(title)}.mp4")

    if not filepath:
        return {
            "success": False,
            "error": "下载完成但无法定位输出文件",
        }

    return {
        "success": True,
        "filepath": os.path.abspath(filepath),
        "title": info.get("title", ""),
    }
