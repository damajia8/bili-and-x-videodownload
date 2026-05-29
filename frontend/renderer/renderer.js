/**
 * renderer.js — 前端交互逻辑
 *
 * 流程:
 *   1. 用户粘贴链接 → 点击「解析」
 *   2. 调 POST /parse → 展示视频信息 + 清晰度列表
 *   3. 用户选择清晰度 + 输出目录 → 点击「开始下载」
 *   4. 调 POST /download → 获取 download_id
 *   5. WebSocket ws://127.0.0.1:8000/ws/{id} → 实时进度推送
 *      (断开时降级为 HTTP 轮询 GET /status/{id})
 *   6. 下载完成 → 显示结果
 */

const BACKEND = "http://127.0.0.1:8000";

// ──────────────────────────────────────────────
// DOM 引用
// ──────────────────────────────────────────────

const urlInput       = document.getElementById("url-input");
const parseBtn       = document.getElementById("parse-btn");
const infoSection    = document.getElementById("info-section");
const videoTitle     = document.getElementById("video-title");
const videoMeta      = document.getElementById("video-meta");
const formatSelect   = document.getElementById("format-select");
const outputDir      = document.getElementById("output-dir");
const browseBtn      = document.getElementById("browse-btn");
const downloadBtn    = document.getElementById("download-btn");
const progressSection = document.getElementById("progress-section");
const progressBar    = document.getElementById("progress-bar");
const progressText   = document.getElementById("progress-text");
const progressSpeed  = document.getElementById("progress-speed");
const resultSection  = document.getElementById("result-section");
const resultText     = document.getElementById("result-text");
const cookiesCheck   = document.getElementById("cookies-check");
const cancelBtn      = document.getElementById("cancel-btn");
const retryBtn       = document.getElementById("retry-btn");
const clearBtn       = document.getElementById("clear-btn");

// ──────────────────────────────────────────────
// 状态
// ──────────────────────────────────────────────

let currentFormats = [];
let selectedFormatId = null;
let currentDownloadId = null;
let wsConnection = null;   // WebSocket 连接
let pollTimer = null;      // HTTP 轮询降级定时器

// ──────────────────────────────────────────────
// 工具
// ──────────────────────────────────────────────

function show(el) { el.classList.remove("hidden"); }
function hide(el) { el.classList.add("hidden"); }

function formatDuration(seconds) {
  if (!seconds || seconds <= 0) return "";
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function formatBytes(bytes) {
  if (!bytes) return "";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  if (bytes < 1024 * 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  return (bytes / (1024 * 1024 * 1024)).toFixed(2) + " GB";
}

function resetUI() {
  hide(infoSection);
  hide(progressSection);
  hide(resultSection);
  currentFormats = [];
  selectedFormatId = null;
}

// ──────────────────────────────────────────────
// Step 1: 解析链接
// ──────────────────────────────────────────────

async function onParse() {
  const url = urlInput.value.trim();
  if (!url) return;

  resetUI();
  parseBtn.disabled = true;
  parseBtn.textContent = "解析中...";

  try {
    const resp = await fetch(`${BACKEND}/parse`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, use_cookies: cookiesCheck.checked }),
    });

    const data = await resp.json();

    if (!resp.ok || !data.success) {
      showError(data.detail || data.error || "解析失败");
      return;
    }

    renderInfo(data);
  } catch (err) {
    showError("无法连接到后端服务, 请确认后端已启动");
  } finally {
    parseBtn.disabled = false;
    parseBtn.textContent = "解析";
  }
}

function renderInfo(data) {
  videoTitle.textContent = data.title || "未知标题";

  const parts = [];
  if (data.duration) parts.push(`时长: ${formatDuration(data.duration)}`);
  if (data.extractor) parts.push(`来源: ${data.extractor}`);
  videoMeta.textContent = parts.join("  |  ");

  // 填充清晰度下拉
  formatSelect.innerHTML = "";
  currentFormats = data.formats || [];

  if (currentFormats.length === 0) {
    formatSelect.innerHTML = '<option value="">自动 (最佳质量)</option>';
    selectedFormatId = null;
  } else {
    currentFormats.forEach((fmt, i) => {
      const opt = document.createElement("option");
      opt.value = fmt.format_id;
      let label = fmt.note || fmt.resolution || fmt.format_id;
      if (fmt.filesize) label += `  (${formatBytes(fmt.filesize)})`;
      opt.textContent = label;
      if (i === 0) opt.selected = true;
      formatSelect.appendChild(opt);
    });
    selectedFormatId = currentFormats[0]?.format_id || null;
  }

  formatSelect.onchange = () => {
    selectedFormatId = formatSelect.value || null;
  };

  // 默认输出目录
  outputDir.value = "";

  show(infoSection);
  hide(progressSection);
  hide(resultSection);
}

// ──────────────────────────────────────────────
// Step 2: 选择目录
// ──────────────────────────────────────────────

function onBrowse() {
  // 浏览器模式: 直接手动输入路径, 点击按钮填入默认值
  if (!outputDir.value) {
    outputDir.value = "videodownload/downloads";
  }
}

// ──────────────────────────────────────────────
// Step 3: 开始下载
// ──────────────────────────────────────────────

async function onDownload() {
  const url = urlInput.value.trim();
  if (!url) return;

  resetUI();
  show(progressSection);
  hide(resultSection);
  setProgress(0, "启动中...", "");

  downloadBtn.disabled = true;
  downloadBtn.textContent = "下载中...";

  const body = {
    url,
    output_dir: outputDir.value || null,
    format_id: selectedFormatId,
    use_cookies: cookiesCheck.checked,
  };

  try {
    const resp = await fetch(`${BACKEND}/download`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

    const data = await resp.json();

    if (!resp.ok || !data.success) {
      showError(data.detail || data.error || "下载启动失败");
      downloadBtn.disabled = false;
      downloadBtn.textContent = "开始下载";
      return;
    }

    // WebSocket 实时进度 (降级: HTTP 轮询)
    currentDownloadId = data.download_id;
    show(cancelBtn);
    startProgressTracking(data.download_id);
  } catch (err) {
    showError("无法连接到后端服务");
    downloadBtn.disabled = false;
    downloadBtn.textContent = "开始下载";
  }
}

// ──────────────────────────────────────────────
// Step 4: 进度追踪 (WebSocket 优先, HTTP 降级)
// ──────────────────────────────────────────────

function startProgressTracking(downloadId) {
  stopProgressTracking();

  // 尝试 WebSocket 实时推送
  const wsUrl = BACKEND.replace("http", "ws") + `/ws/${downloadId}`;

  try {
    wsConnection = new WebSocket(wsUrl);

    wsConnection.onopen = () => {
      console.log("WebSocket 已连接");
      setProgress(0, "解析视频中...", "");
    };

    wsConnection.onmessage = (event) => {
      const data = JSON.parse(event.data);
      handleProgressData(data);
    };

    wsConnection.onerror = () => {
      console.warn("WebSocket 连接失败, 降级为 HTTP 轮询");
      wsConnection = null;
      startHttpPolling(downloadId);
    };

    wsConnection.onclose = () => {
      wsConnection = null;
    };
  } catch (err) {
    console.warn("WebSocket 不可用, 降级为 HTTP 轮询");
    startHttpPolling(downloadId);
  }
}

function handleProgressData(data) {
  const status = data.status;

  if (status === "completed") {
    stopProgressTracking();
    setProgress(100, "下载完成！", "");
    showResult("success", `✅ 已保存到: ${data.filepath || "本地目录"}`);
    resetDownloadBtn();
  } else if (status === "failed") {
    stopProgressTracking();
    showError(data.error || "下载失败");
    resetDownloadBtn();
  } else if (status === "cancelled" || status === "cancelling") {
    stopProgressTracking();
    setProgress(0, "已取消", "");
    show(resultSection);
    hide(cancelBtn);
    resultText.className = "";
    resultText.textContent = "⏹ 下载已取消";
    hide(retryBtn);
    show(clearBtn);
    resetDownloadBtn();
  } else if (status === "downloading") {
    const pct = parseFloat(data.percent) || 0;
    const speed = data.speed ? `${(data.speed / 1024 / 1024).toFixed(1)} MB/s` : "";
    const eta = data.eta ? `剩余 ${data.eta}s` : "";
    setProgress(pct, `下载中... ${pct.toFixed(1)}%`, [speed, eta].filter(Boolean).join("  |  "));
  } else if (status === "downloading" && parseFloat(data.percent || "0") === 0) {
    setProgress(0, "解析视频中...", "");
  } else {
    setProgress(0, "排队中...", "");
  }
}

function startHttpPolling(downloadId) {
  stopProgressTracking();

  pollTimer = setInterval(async () => {
    try {
      const resp = await fetch(`${BACKEND}/status/${downloadId}`);
      if (!resp.ok) {
        stopProgressTracking();
        showError("查询进度失败");
        resetDownloadBtn();
        return;
      }

      const data = await resp.json();
      handleProgressData(data);
    } catch (err) {
      console.error("轮询错误:", err);
    }
  }, 800);
}

function stopProgressTracking() {
  if (wsConnection) {
    wsConnection.close();
    wsConnection = null;
  }
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

function setProgress(pct, text, speedText) {
  progressBar.style.width = `${Math.min(100, Math.max(0, pct))}%`;
  progressText.textContent = text;
  progressSpeed.textContent = speedText;
}

function showResult(type, msg) {
  show(resultSection);
  resultText.className = type;  // "success" or "error"
  resultText.textContent = msg;

  // 成功: 显示清除按钮; 失败: 显示重试+清除
  if (type === "success") {
    hide(retryBtn);
    show(clearBtn);
  } else {
    show(retryBtn);
    show(clearBtn);
  }
}

function showError(msg) {
  show(resultSection);
  resultText.className = "error";
  resultText.textContent = `❌ ${msg}`;
  hide(progressSection);
  hide(cancelBtn);
  show(retryBtn);
  show(clearBtn);
}

function resetDownloadBtn() {
  downloadBtn.disabled = false;
  downloadBtn.textContent = "开始下载";
  hide(cancelBtn);
  currentDownloadId = null;
}

// ──────────────────────────────────────────────
// 取消 / 重试 / 清除
// ──────────────────────────────────────────────

async function onCancel() {
  if (!currentDownloadId) return;

  cancelBtn.disabled = true;
  cancelBtn.textContent = "取消中...";

  try {
    await fetch(`${BACKEND}/download/${currentDownloadId}`, {
      method: "DELETE",
    });
  } catch (err) {
    console.error("取消请求失败:", err);
  } finally {
    // 无论后端是否响应, 立即停止本地追踪
    stopProgressTracking();
    setProgress(0, "已取消", "");
    show(resultSection);
    hide(cancelBtn);
    resultText.className = "";
    resultText.textContent = "⏹ 下载已取消";
    hide(retryBtn);
    show(clearBtn);
    resetDownloadBtn();
  }
}

function onRetry() {
  // 隐藏结果区, 直接用当前 URL + 目录重试下载
  hide(resultSection);
  hide(retryBtn);
  hide(clearBtn);

  if (!urlInput.value.trim()) return;

  show(progressSection);
  setProgress(0, "重试中...", "");

  downloadBtn.disabled = true;
  downloadBtn.textContent = "下载中...";

  const body = {
    url: urlInput.value.trim(),
    output_dir: outputDir.value || null,
    format_id: selectedFormatId,
  };

  body.use_cookies = cookiesCheck.checked;

  fetch(`${BACKEND}/download`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
    .then((resp) => resp.json())
    .then((data) => {
      if (!data.success) {
        showError(data.detail || data.error || "重试失败");
        resetDownloadBtn();
        return;
      }
      currentDownloadId = data.download_id;
      show(cancelBtn);
      startProgressTracking(data.download_id);
    })
    .catch(() => {
      showError("无法连接到后端服务");
      resetDownloadBtn();
    });
}

function onClear() {
  stopProgressTracking();
  resetUI();
  hide(resultSection);
  hide(retryBtn);
  hide(clearBtn);
  hide(cancelBtn);
  downloadBtn.disabled = false;
  downloadBtn.textContent = "开始下载";
  currentDownloadId = null;
}

// ──────────────────────────────────────────────
// 页面关闭提醒
// ──────────────────────────────────────────────

window.addEventListener("beforeunload", (e) => {
  if (currentDownloadId) {
    e.preventDefault();
    e.returnValue = "下载正在进行中, 确定要离开吗？";
    return e.returnValue;
  }
});

// ──────────────────────────────────────────────
// 事件绑定
// ──────────────────────────────────────────────

parseBtn.addEventListener("click", onParse);
browseBtn.addEventListener("click", onBrowse);
downloadBtn.addEventListener("click", onDownload);
cancelBtn.addEventListener("click", onCancel);
retryBtn.addEventListener("click", onRetry);
clearBtn.addEventListener("click", onClear);

urlInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") onParse();
});
