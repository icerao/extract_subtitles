# 音视频字幕解析（Whisper + FastAPI）

一个极简 Web 服务：访问 `/?url=...` 即自动下载音视频、转写中文字幕并在同页展示（左侧播放器、右侧字幕）。字幕保存到本地 SQLite，不保存字幕文件。

## License
MIT License. See `LICENSE`.

## 特性
- 单页面入口，URL 直链即解析
- 字幕含时间轴，点击跳转播放位置
- 下载进度写入数据库并展示
- SQLite 缓存同 URL 结果，重复访问无需重跑
- 分段转写减少长音频“后段漂移”
- CPU 默认可用，支持 NVIDIA GPU 加速

## 快速开始（Docker，CPU）
```bash
docker compose up -d --build
```
访问示例：
```
http://localhost:8000/?url=https://example.com/video.mp4
```

## 配置参数（环境变量）
| 变量 | 默认值 | 说明 |
|---|---|---|
| `WHISPER_MODEL` | `medium` | 模型大小：`tiny`/`base`/`small`/`medium`（越大越慢越准） |
| `WHISPER_DEVICE` | `cpu` | 推理设备：`cpu` / `cuda` / `auto` |
| `MAX_DURATION_SECONDS` | `0` | 限制转写时长（秒），`0` 表示不限制 |
| `CHUNK_SECONDS` | `300` | 分段转写每段时长（秒），建议 180–300 |

示例：
```bash
WHISPER_MODEL=small MAX_DURATION_SECONDS=120 docker compose up -d --build
```

## URL 参数
- `url`：音视频直链（mp4/mp3 等）
- `retry=1`：强制重新解析并覆盖缓存

示例：
```
http://localhost:8000/?url=...&retry=1
```

## GPU 加速（NVIDIA）
前提：宿主机已安装 NVIDIA 驱动与 `nvidia-container-toolkit`。

启动 GPU 版本：
```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```
GPU 模式会自动设置：
- `WHISPER_DEVICE=cuda`
- `NVIDIA_VISIBLE_DEVICES=all`
- `NVIDIA_DRIVER_CAPABILITIES=compute,utility`

一键安装前置依赖（Docker + NVIDIA Container Toolkit）：
```bash
./scripts/setup-nvidia-docker.sh
```

如遇 `unknown or invalid runtime name: nvidia`：
```bash
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
docker info | grep -i runtime
```

## 数据存储
- 数据库：`./data/db.sqlite`
- 临时下载/转码文件会在完成后自动删除

## 本地开发（可选）
```bash
pip install -r requirements.txt
uvicorn app:app --reload
```

## GitLab 手动部署（可选）
项目包含 `.gitlab-ci.yml`，提供手动部署任务 `deploy_remote`。
需要在 GitLab CI/CD 变量中配置：
- `DEPLOY_HOST` / `DEPLOY_USER` / `DEPLOY_PATH` / `DEPLOY_SSH_KEY`
- 可选：`DEPLOY_PORT` / `COMPOSE_FILES` / `REMOTE_ENV_VARS` / `REMOTE_DOCKER_PREFIX`

## 目录结构
```
.
├─ app.py
├─ templates/
├─ docker-compose.yml
├─ docker-compose.gpu.yml
├─ Dockerfile
├─ Dockerfile.gpu
├─ requirements.txt
├─ requirements-gpu.txt
└─ data/  # 运行时生成
```
