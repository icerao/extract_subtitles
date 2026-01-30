# 音视频字幕解析（Whisper + FastAPI）

一个极简 Web 服务：访问 `/?url=...` 即自动下载音视频、转写中文字幕并在同页展示（左侧播放器、右侧字幕）。字幕保存到本地 SQLite，不保存字幕文件。

## 部署（Docker）
```bash
docker compose up -d --build
```
访问示例：
```
http://localhost:8000/?url=https://example.com/video.mp4
```

## 主要环境变量
在 `docker compose` 启动时可覆盖：

- `WHISPER_MODEL`：Whisper 模型名（默认 `medium`）
  - 可选：`tiny` / `base` / `small` / `medium` 等（越大越慢、越准）
- `WHISPER_DEVICE`：推理设备（默认 `cpu`，可选 `cuda` 或 `auto`）
- `MAX_DURATION_SECONDS`：限制转写的音频时长（秒）
  - 默认 `0` 表示不限制；用于长视频快速测试可设置如 `120`
- `CHUNK_SECONDS`：分段转写的单段时长（秒）
  - 默认 `300`（5分钟）；分段可减少长音频“后段漂移”

示例：
```bash
WHISPER_MODEL=tiny MAX_DURATION_SECONDS=120 docker compose up -d --build
```

## GPU 加速（NVIDIA）
前提：宿主机已安装 NVIDIA 驱动与 nvidia-container-toolkit。

使用 GPU 版本 Dockerfile 与 compose 覆盖：  
```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

GPU 模式会自动设置：  
- `WHISPER_DEVICE=cuda`
 - `NVIDIA_VISIBLE_DEVICES=all`
 - `NVIDIA_DRIVER_CAPABILITIES=compute,utility`

如需一键安装前置依赖（Docker + NVIDIA Container Toolkit），可在 NVIDIA Linux 设备上运行：  
```bash
./scripts/setup-nvidia-docker.sh
```

如果出现 `unknown or invalid runtime name: nvidia`：
1) 确认已安装 NVIDIA 驱动与 nvidia-container-toolkit  
2) 运行以下命令配置 Docker runtime 并重启 Docker：
```bash
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
docker info | grep -i runtime
```

## GitLab 手动部署流水线
项目包含 `.gitlab-ci.yml`，提供 **手动** 部署任务 `deploy_remote`。  
在 GitLab CI/CD 变量中配置以下参数：

- `DEPLOY_HOST`：目标服务器 IP/域名
- `DEPLOY_USER`：SSH 用户名
- `DEPLOY_PATH`：部署目录（远程路径）
- `DEPLOY_SSH_KEY`：SSH 私钥（建议使用 CI/CD Secret 变量）
- `DEPLOY_PORT`：SSH 端口（可选，默认 22）
- `COMPOSE_FILES`：compose 文件列表（可选，默认 `docker-compose.yml`）  
  - 例如 GPU：`docker-compose.yml docker-compose.gpu.yml`
- `REMOTE_ENV_VARS`：可选，传给远程命令的环境变量  
  - 例如：`WHISPER_MODEL=medium MAX_DURATION_SECONDS=0`
- `REMOTE_DOCKER_PREFIX`：可选，例如远程需要 sudo：`sudo `

## 使用说明
- 入口只有一个页面：`/?url=视频或音频直链`
- 如果 URL 已经解析过，会直接展示缓存的字幕
- 处理中的任务会显示“处理中”，请手动刷新
- 如需强制重新解析，追加参数：`&retry=1`

## 数据存储
- SQLite 数据库：`./data/db.sqlite`
- 任务与字幕分段均存入数据库
- 临时下载/转码文件会在完成后自动删除

## 说明
- 默认 CPU 运行，无需 GPU
- 仅支持 mp4/mp3 等直链 URL
- 前端界面简洁，字幕点击可跳转播放位置
