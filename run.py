"""启动脚本：后端 API + 前端页面"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(HERE, "videodownload")
FRONTEND_DIR = os.path.join(HERE, "frontend", "renderer")

sys.path.insert(0, BACKEND_DIR)
from main import app
from fastapi.staticfiles import StaticFiles

app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True))

if __name__ == "__main__":
    import uvicorn
    print("Server starting at http://127.0.0.1:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
