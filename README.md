# 视频下载工具

本地视频链接解析与下载工具，支持 Bilibili / X (Twitter) 等平台。

## 环境要求

- Python 3.10+
- 项目目录下的 `cookies.txt`（从浏览器导出，解决 B站 反爬）

## 快速开始

首次使用运行 `setup.bat`，之后双击 `videodownload.bat`，浏览器自动打开 `http://127.0.0.1:8000`。

## 使用步骤

### 1. 导出 Cookie（一次性）

B站 需要登录态才能解析。在 Chrome 安装扩展 [Get cookies.txt LOCALLY](https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc)，访问 bilibili.com 后导出 `cookies.txt`，放到：

```
videodownload\videodownload\cookies.txt
```

### 2. 解析视频

1. 粘贴视频链接
2. 勾选「从 Chrome 提取 Cookie」
3. 点击「解析」

显示视频标题、时长、可选清晰度列表。

### 3. 下载视频

1. 选择清晰度
2. 输入保存路径（如 `D:\videos`）
3. 点击「开始下载」

进度条实时更新，下载完成显示保存路径。如果勾选 Cookie，可下载收藏夹和充电专属内容（需要账号有相应权限）。

## 命令行使用

```cmd
cd videodownload
.venv\Scripts\python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

浏览器打开 `http://127.0.0.1:8000`。

## API

| 端点 | 方法 | 说明 |
|------|------|------|
| `/parse` | POST | 解析视频，返回标题+清晰度 |
| `/download` | POST | 启动下载，返回 download_id |
| `/status/{id}` | GET | 查询下载进度 |
| `/ws/{id}` | WS | WebSocket 实时进度 |

## 已知限制

- B站 1080p+ 需要 ffmpeg（否则只能 360p）
- 充电视频需对应 UP 主的付费权限
- X (Twitter) 视频需 cookie 且网络可访问

## 目录结构

```
videodownload/
├── videodownload/      ← 后端 (FastAPI + yt-dlp)
├── frontend/renderer/  ← 前端 (HTML/JS/CSS)
├── run.py              ← 启动入口
├── videodownload.bat   ← 双击启动
└── .venv/              ← 虚拟环境 (自动创建)
```
