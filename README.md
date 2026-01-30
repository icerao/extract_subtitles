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
- `MAX_DURATION_SECONDS`：限制转写的音频时长（秒）
  - 默认 `0` 表示不限制；用于长视频快速测试可设置如 `120`
- `CHUNK_SECONDS`：分段转写的单段时长（秒）
  - 默认 `300`（5分钟）；分段可减少长音频“后段漂移”

示例：
```bash
WHISPER_MODEL=tiny MAX_DURATION_SECONDS=120 docker compose up -d --build
```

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
