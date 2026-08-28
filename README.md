# VideoCreat — 英语故事动画工坊

儿童卡通风格英语启蒙视频制作工具：输入主题 + 目标单词，自动生成中文小故事、
AI 分镜插图，并合成带配音的字幕视频。零第三方依赖（Python 标准库 + urllib）。

## 功能

- 📖 AI 生成约 1 分钟的儿童英语启蒙小故事（自动切分为 10 个分镜）
- 🖼️ 按 AI 插图提示词批量生成分镜图片（Agnes Image）
- 🎬 合成带字幕的故事视频（Agnes Video）
- 📚 词库管理（wordlist / wordbank）
- 🌐 内置 Web 服务器（`server.py`，端口 8081）

## 快速开始

```cmd
cd scripts
start_server.cmd
```

浏览器打开 http://localhost:8081

## 配置密钥（必须）

项目自身不入库任何密钥。在 `scripts/secret.cmd` 中配置（参考 `start_tunnel.cmd` 的读取方式）：

```cmd
set WEB_TOKEN=你的访问口令
set NATFRP_TOKEN=你的樱花frp令牌
set AGNES_CHAT_KEY=sk-xxxx
set AGNES_IMAGE_KEY=sk-xxxx
set AGNES_VIDEO_KEY=sk-xxxx
set BIGMODEL_KEY=xxxx.xxxx
```

也可以用同名环境变量代替（环境变量优先）。

## 公网访问（可选）

`scripts/start_tunnel.cmd` 通过 SakuraFrp 隧道把本地 8081 暴露到公网，需要 `frpc.exe` 与 `secret.cmd` 中的 `NATFRP_TOKEN`。

## 目录结构

```
server.py          后端（HTTP 服务 + AI 调用 + 视频合成）
static/            前端页面
data/              项目数据（故事 JSON、词库；images/ 为生成的图片）
scripts/           启动脚本与运维工具（secret.cmd 不入库）
```
