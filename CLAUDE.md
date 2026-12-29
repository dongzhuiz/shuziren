# 会讲课的“我”
用我的照片、录音和一篇文本，生成约 30 秒的数字人讲解视频（1280x720 MP4）。

## 运行环境
- Windows 10/11（或 macOS），没有 NVIDIA GPU，所有模型只能在 CPU 上跑或调用云端 API
- Python 3.11，虚拟环境 .venv；FFmpeg 用 imageio_ffmpeg.get_ffmpeg_exe() 获取
- 大模型：DeepSeek，OpenAI 兼容接口 https://api.deepseek.com/chat/completions，模型 deepseek-flash

## 技术选型
- 后端 FastAPI + uvicorn，只监听 127.0.0.1:8899
- 前端原生 HTML/CSS/JS（不用 React/Vue，不需要构建），放在 web/
- 代码放在 talkingme/ 包里，每个模块一个文件：script.py voice.py avatar.py lipsync.py compose.py classroom.py wan.py
- 所有运行数据放在 data/，用一个 data/state.json 记录状态

## 必须遵守
- API Key 只从环境变量 DEEPSEEK_API_KEY 或 data/secrets.json 读取，绝不写进代码
- data/、.venv/、*.mp4、*.wav、*.jpg 写进 .gitignore，照片和录音不上传
- 界面文字、报错信息、代码注释都用中文
- 每个模块都要有 pytest 测试，测试中不调用真实的 DeepSeek 和模型
- 每次改完代码，运行 python -m pytest -q 确认通过
- 成片右上角标注“AI 生成 · 本人授权”
