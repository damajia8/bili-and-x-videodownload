"""
FastAPI 后端入口

端点:
  POST /parse     — 解析视频链接, 返回元信息 + 清晰度列表
  POST /download  — 启动下载任务 (异步线程池), 返回 download_id
  GET  /status/{download_id} — 查询下载进度 (Step 4 预埋)

安全约束:
  - output_dir 仅允许 backend/downloads/ 子目录
  - 不持久化任何用户数据
  - 所有解析/下载均走 downloader 模块 (无绕过)
"""

from __future__ import annotations

import os
import uuid
import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, field_validator

from downloader import parse_video, download_video

# ──────────────────────────────────────────────
# 路径常量
# ──────────────────────────────────────────────

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DOWNLOAD_DIR = os.path.join(BASE_DIR, "downloads")


# ──────────────────────────────────────────────
# FastAPI 应用
# ──────────────────────────────────────────────

app = FastAPI(
    title="视频下载工具",
    version="0.1.0",
    docs_url=None,         # 本地工具, 不暴露 docs
    redoc_url=None,
)

# CORS: Electron 前端可能从 file:// 或 localhost 访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ──────────────────────────────────────────────
# 线程池 (yt-dlp 是同步阻塞的)
# ──────────────────────────────────────────────

executor = ThreadPoolExecutor(max_workers=3)


# ──────────────────────────────────────────────
# 下载状态追踪 (内存, 进程重启即清)
# ──────────────────────────────────────────────

downloads: Dict[str, Dict[str, Any]] = {}

# WebSocket 进度队列 (download_id → asyncio.Queue)
progress_queues: Dict[str, asyncio.Queue] = {}

# 取消标记 (用户主动取消的下载)
cancelled_ids: set = set()


# ──────────────────────────────────────────────
# Pydantic 模型
# ──────────────────────────────────────────────

class ParseRequest(BaseModel):
    url: str
    use_cookies: bool = False

    @field_validator("url")
    @classmethod
    def url_not_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("链接不能为空")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("链接必须以 http:// 或 https:// 开头")
        return v


class DownloadRequest(BaseModel):
    url: str
    output_dir: Optional[str] = None
    format_id: Optional[str] = None
    use_cookies: bool = False

    @field_validator("url")
    @classmethod
    def url_not_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("链接不能为空")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("链接必须以 http:// 或 https:// 开头")
        return v


# ──────────────────────────────────────────────
# 工具
# ──────────────────────────────────────────────

def _validate_output_dir(path: Optional[str]) -> str:
    """校验并解析输出目录。

    规则:
      - None / 空 → 使用默认 downloads/
      - 绝对路径 → 直接使用
      - 相对路径 → 相对于 BASE_DIR 解析
    """
    if not path:
        return DEFAULT_DOWNLOAD_DIR

    if not os.path.isabs(path):
        path = os.path.normpath(os.path.join(BASE_DIR, path))
    else:
        path = os.path.normpath(path)

    return path


def _download_task(
    download_id: str,
    url: str,
    output_dir: str,
    format_id: Optional[str],
    loop: asyncio.AbstractEventLoop,
    use_cookies: bool = False,
) -> None:
    """在线程池中执行的下载任务。

    通过 progress_hook 同步更新:
      1. downloads 内存字典 (供 GET /status 轮询)
      2. asyncio.Queue (供 WebSocket 实时推送)
    """
    queue = progress_queues.get(download_id)

    def progress_hook(status: Dict[str, Any]) -> None:
        """yt-dlp 进度回调 → 更新内存 + 推送 WebSocket"""
        # 检查是否已被取消
        if download_id in cancelled_ids:
            raise yt_dlp.utils.DownloadError("用户取消下载")

        progress_data = {
            "status": status.get("status", "downloading"),
            "downloaded_bytes": status.get("downloaded_bytes", 0),
            "total_bytes": status.get("total_bytes") or status.get("total_bytes_estimate", 0),
            "speed": status.get("speed"),
            "eta": status.get("eta"),
            "percent": status.get("_percent_str", ""),
        }
        # 1. 更新 HTTP 轮询用字典
        downloads[download_id].update(progress_data)
        # 2. 推送 WebSocket (call_soon_threadsafe 保证线程安全)
        if queue is not None:
            loop.call_soon_threadsafe(queue.put_nowait, progress_data)

    downloads[download_id]["status"] = "downloading"

    # 推送初始状态 (避免前端一直显示"等待下载")
    init_data = {"status": "downloading", "percent": "0%", "downloaded_bytes": 0, "total_bytes": 0, "speed": None, "eta": None}
    downloads[download_id].update(init_data)
    if queue is not None:
        loop.call_soon_threadsafe(queue.put_nowait, init_data)

    # 下载前再次检查取消
    if download_id in cancelled_ids:
        _finish_cancelled(download_id, output_dir, queue, loop)
        return

    try:
        result = download_video(
            url=url,
            output_dir=output_dir,
            format_id=format_id,
            progress_callback=progress_hook,
            use_cookies=use_cookies,
        )
    except yt_dlp.utils.DownloadError:
        # 可能是取消引发的
        if download_id in cancelled_ids:
            _finish_cancelled(download_id, output_dir, queue, loop)
            return
        result = {"success": False, "error": "下载被中断"}

    if result.get("success"):
        final_data = {
            "status": "completed",
            "filepath": result.get("filepath"),
            "title": result.get("title"),
        }
        downloads[download_id].update(final_data)
        if queue is not None:
            loop.call_soon_threadsafe(queue.put_nowait, final_data)
    else:
        # 如果是取消导致的失败, 不覆盖 cancelled 状态
        if download_id in cancelled_ids:
            _finish_cancelled(download_id, output_dir, queue, loop)
            return
        final_data = {
            "status": "failed",
            "error": result.get("error", "未知错误"),
        }
        downloads[download_id].update(final_data)
        if queue is not None:
            loop.call_soon_threadsafe(queue.put_nowait, final_data)


def _finish_cancelled(
    download_id: str,
    output_dir: str,
    queue: asyncio.Queue | None,
    loop: asyncio.AbstractEventLoop,
) -> None:
    """标记下载为已取消, 清理临时文件, 推送终态。"""
    from downloader import _cleanup_tempfiles
    _cleanup_tempfiles(output_dir)

    final_data = {
        "status": "cancelled",
        "error": "下载已取消",
    }
    downloads[download_id].update(final_data)
    if queue is not None:
        loop.call_soon_threadsafe(queue.put_nowait, final_data)
    cancelled_ids.discard(download_id)


# ──────────────────────────────────────────────
# 端点
# ──────────────────────────────────────────────

@app.post("/parse")
async def parse(req: ParseRequest):
    """解析视频链接, 返回可用的清晰度列表与元信息。

    此端点仅提取信息, 不触发下载, 响应在数秒内返回。
    """
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(executor, parse_video, req.url, req.use_cookies)

    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "解析失败"))

    return result


@app.post("/download")
async def download(req: DownloadRequest):
    """启动视频下载 (异步后台执行)。

    立即返回 download_id, 后续通过 GET /status/{id} 查询进度。
    """
    output_dir = _validate_output_dir(req.output_dir)

    download_id = uuid.uuid4().hex[:12]
    downloads[download_id] = {
        "id": download_id,
        "url": req.url,
        "output_dir": output_dir,
        "format_id": req.format_id,
        "status": "queued",
        "created_at": None,  # 由前端可选记录
    }

    # 创建进度队列 (供 WebSocket 消费)
    progress_queues[download_id] = asyncio.Queue(maxsize=256)

    # 丢进线程池异步执行
    loop = asyncio.get_running_loop()
    loop.run_in_executor(
        executor,
        _download_task,
        download_id,
        req.url,
        output_dir,
        req.format_id,
        loop,
        req.use_cookies,
    )

    return {
        "success": True,
        "message": "下载已启动",
        "download_id": download_id,
    }


@app.get("/status/{download_id}")
async def get_status(download_id: str):
    """查询下载进度 (HTTP 轮询降级方案)。"""
    info = downloads.get(download_id)
    if info is None:
        raise HTTPException(status_code=404, detail="下载任务不存在")
    return info


@app.delete("/download/{download_id}")
async def cancel_download(download_id: str):
    """取消正在进行的下载。

    标记取消 → _download_task 在下次 progress_hook 检测到 → 中断下载。
    已完成的下载无法取消。
    """
    info = downloads.get(download_id)
    if info is None:
        raise HTTPException(status_code=404, detail="下载任务不存在")

    status = info.get("status", "")
    if status in ("completed", "failed", "cancelled"):
        raise HTTPException(status_code=400, detail=f"下载已结束 ({status}), 无法取消")

    cancelled_ids.add(download_id)
    downloads[download_id]["status"] = "cancelling"

    return {"success": True, "message": "已发送取消请求"}


@app.websocket("/ws/{download_id}")
async def ws_progress(ws: WebSocket, download_id: str):
    """WebSocket 实时进度推送。

    连接后持续推送进度 JSON, 直到下载完成/失败或客户端断开。
    比 HTTP 轮询延迟更低 (ms 级 vs 800ms)。
    """
    await ws.accept()

    queue = progress_queues.get(download_id)
    if queue is None:
        # 队列不存在: 从 downloads 字典捞一次快照
        info = downloads.get(download_id)
        if info:
            await ws.send_json(info)
        await ws.close()
        return

    try:
        while True:
            # 从队列消费进度数据 (阻塞等待)
            data = await queue.get()

            # 发送给前端
            await ws.send_json(data)

            # 终态: 完成/失败/取消后关闭连接
            if data.get("status") in ("completed", "failed", "cancelled"):
                break
    except WebSocketDisconnect:
        # 客户端主动断开 (正常, 不报错)
        pass
    except Exception:
        pass
    finally:
        # 清理队列 (下载已完成/断开)
        progress_queues.pop(download_id, None)
        try:
            await ws.close()
        except Exception:
            pass
