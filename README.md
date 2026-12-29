# 会讲课的“我” · 数字人双师课堂

一个面向教育技术实践的本地数字人课堂平台：用授权照片、语音和讲稿生成数字人讲解，支持双师同讲、师生问答、SCC 课堂编排、智能白板推演和“可参与微课”。项目按教材 **M1～M5** 逐步推进：先让数字人“会讲课”，再让课堂“讲清楚”，最后让学习者“在课里做事”。

当前重点不是继续堆单人讲解视频，而是把已经跑通的链路沉淀成一条可复现的 **“双师课堂 + 智能白板 + 互动课件”** 方案。

---

## 一、理念与设计原则

1. **双师课堂是主线**
   不做单人微课形态。系统围绕两位角色展开：双师同讲，或一师一生问答。单人链路只作为底层能力保留。

2. **讲解—板书—互动闭环**
   - M1～M3：数字人、语音、双人对话与 SCC 课堂编排；
   - M4：公式、函数图像和结论随讲解逐笔出现；
   - M5：把讲完的微课改造成“可参与的微课”，让学习者作答、被追问、再修正。

3. **镜头规则（完整课例执行）**
   依据教材模块四：
   - 讲题/推演段落：**人物撤出，只出声音，画面给板面**；
   - 对话段落：人物照常出镜；
   - 全片折回两人同框不超过 2 次；
   - 前后保留开场和总结镜头。

   当前 30 秒浅色版是“对话 + 板演”演示片段，人物全程在两侧，尚未执行完整课的撤人切换。

4. **先算后讲，教师确认**
   数学内容先用程序验算（`data/board/verify_report.json`），再生成讲稿和板书；模型输出只是草稿，教师确认后才进入课件。这条纪律同时适用于 M4 板书和 M5 互动内容。

5. **板书挂在句子上**
   每个板书动作属于讲稿的某一句，时间从该句 `speech_start/end` 推导，不写死秒数。板面分五区：已知与所求、推演区、图形区、思路路线、结论栏；板书只累加，只有“划掉”是删除动作。

6. **互动少而准（M5）**
   每节课只保留三项互动，每项至多一处，另配 3～5 道课末测验：
   - 错因辨析：数字学生提出典型错误想法，数字教师顺着推到矛盾；
   - 多解与变式：两条思路并排比较，只改一个条件，追问哪几步跟着变；
   - 教会数字学生：学习者用自己的话讲，数字学生故意说错一处再追问。

7. **记录要分清**
   没有提示时的第一次作答，和得到提示后的再次作答，分开记、分开数。课件作答正确率不能直接表述为“学习效果”。

8. **低成本、可复现、本地优先**
   口型同步默认本地 Wav2Lip，万相 `wan2.2-s2v` 作为可选云端引擎；能用已有语音和镜头复用的地方不重复调用云端。每条成片的生成方式、任务号和费用都留在 `data/` 中。

9. **合规与边界**
   照片、录音、讲稿和成片默认保存在本地；使用百炼/万相时图片和音频会发送到阿里云 DashScope，页面和 README 都明确说明。API Key 只从环境变量或 `data/secrets.json` 读取，绝不写进代码。成片右上角标注“AI 生成 · 本人授权”。

---

## 二、当前进度（2026-12-29）

| 模块 | 状态 | 说明 |
|---|---|---|
| M1～M3：单人、双人、SCC 课堂 | 已实现 | FastAPI + 原生前端，双人成片、课堂编排、控制台、大屏均已接通 |
| M4：智能白板 | 已完成实验与 30 秒演示 | 板书渲染器、sympy 验算、净底重生成、倾听 loop、浅色教室合成；尚未接进 `talkingme/` 和前端 |
| M5：可参与的微课 | 首节样课可试学 | 三次函数 100 秒互动课，支持三处暂停、重答、数字学生追问和学习记录导出 |

打开[平台首页](http://127.0.0.1:8899/)即可上传素材、编辑讲稿和制作成片。也可以从首页的“互动网课”卡片、侧栏或成片页进入三次函数示范课。离线试学时，解压 `data/board/out/三次函数互动微课.zip` 并打开其中的 `index.html`。单独播放 `lesson.mp4` 可以连续看完讲解。数字人只在引入和端点辨析时出镜。

课件在 58 秒、84 秒和片尾分别进行错因辨析、变式迁移和教会数字学生。随后进入 4 道课末单选题，每题 25 分，只答一次，提交后显示解析。平台把匿名作答写入 `data/state.json` 的 `lesson_records`，离线版在浏览器保留本次试学进度。完成后可以导出 JSON 记录，包含首答、提示后重答、开放题原话、测验逐题选择和总分。

成片目录（相对 `data/`）

- `classroom_sample_100/classroom_demo_100s.mp4`：100 秒双师课堂片，20 个万相镜头，已接入“课堂样片”区
- `board/out/m4_board_30s.mp4`：板演版 30 秒（人物退到画外）
- `board/out/m4_board_duo_30s.mp4`：从课堂实景抠像的双师版（旧方案）
- `board/out/m4_board_duo_clean_30s.mp4`：净底双师版（深色背景）
- `board/out/m4_board_duo_clean_light_30s.mp4`：浅色教室版，30.8 秒
- `board/out/interactive100/lesson.mp4`：浅色互动课，100 秒。制作脚本和本课验算记录位于 `board/lesson100/`。

> 本地服务用 `python app.py` 启动，只监听 `127.0.0.1:8899`。当前服务未运行时，直接打开成片文件也可以演示。

---

## 三、项目结构

```
shuziren/
├── app.py                     # FastAPI 入口和接口
├── talkingme/
│   ├── store.py               # data/state.json 状态读写
│   ├── script.py              # 讲稿与双人对话生成（DeepSeek）
│   ├── voice.py               # 音色分析、单/双人语音合成、字幕时间轴
│   ├── lipsync.py             # Wav2Lip 口型同步（CPU）
│   ├── avatar.py              # 数字人视频（单/双人、口型同步 / 轻微动态）
│   ├── wan.py                 # 万相 wan2.2-s2v 云端数字人适配器
│   ├── classroom.py           # SCC 双师课堂编排与 0.999… 示例
│   ├── compose.py             # 1280×720 成片合成（单人 / 双人）
│   └── sample.py              # 100 秒课堂样片的读取与重渲染
├── web/index.html             # 单文件前端（原生 HTML/CSS/JS）
├── tests/                     # pytest 测试（不调用真实 DeepSeek / 百炼 / 万相）
├── M1_v3.pdf ～ M5.pdf        # 教材模块
├── requirements.txt
├── README.md
└── data/                      # 运行数据（已忽略，不提交）
    ├── state.json
    ├── classroom_sample_100/  # 100 秒课堂片、分镜、音频、万相镜头
    ├── classroom_ppt/         # 虚拟演播室、侧身人物底板与早期 30 秒实验
    ├── board/                 # M4 白板与净底双师成片
    │   ├── script_math.json   # 三次函数板书脚本
    │   ├── verify_math.py / verify_report.json
    │   ├── render_board.py    # 板书渲染器（text/formula/plot/hline/card）
    │   ├── clean_plates/      # 纯灰底人物板 person_a.png / person_b.png
    │   ├── clips_clean/       # 净底重生成的 line_12～18.mp4
    │   ├── loops/             # listen_a.mp4 / listen_b.mp4 / silence_4s.wav
    │   ├── run_wan_clean.py   # 批量生成说话片段
    │   ├── run_wan_listen.py  # 生成 4 秒倾听 loop
    │   ├── make_m4_duo_clean_light_30s.py
    │   └── out/               # 成片、封面、中间音频
    ├── wan_test/              # 早期万相单段/双人小样
    ├── tts_test_qwen/         # 百炼音色试听与本地预览
    ├── m4_text.txt            # 教材模块四提取文本
    └── m5_text.txt            # 教材模块五提取文本
```

`data/`、`.venv/` 和音视频/图片产物都在 `.gitignore` 中；照片、录音和密钥不会进入版本库。

---

## 四、安装与启动

1. 准备 Windows 10/11 或 macOS，安装 Python 3.11。
2. 在项目目录创建并激活虚拟环境：

   ```bat
   cd /d E:\shuziren
   py -3.11 -m venv .venv
   .venv\Scripts\activate
   ```

3. 安装依赖：

   ```bash
   pip install -r requirements.txt
   ```

4. 可选：本地口型同步模型（约 205 MB，放到 `data/models/`）：

   ```bash
   python -c "import os, urllib.request; os.makedirs('data/models', exist_ok=True); urllib.request.urlretrieve('https://hf-mirror.com/vnalex/wav2lip-256-onnx/resolve/main/wav2lip_256.onnx', 'data/models/wav2lip_256.onnx')"
   python -c "import os, urllib.request; os.makedirs('data/models', exist_ok=True); urllib.request.urlretrieve('https://hf-mirror.com/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx', 'data/models/face_detection_yunet_2023mar.onnx')"
   ```

   没有模型时，数字人页会自动退回“轻微动态”。

5. 可选：M4 白板与净底成片脚本额外依赖（不在 `requirements.txt` 中）：

   ```bash
   pip install rembg matplotlib sympy
   ```

   `rembg` 首次运行会下载 `u2netp` 模型；没有网络时只影响 `data/board/` 下的离线脚本，不影响主程序。

6. 配置 API Key（二选一）：

   - 环境变量：`DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`
   - 或 `data/secrets.json`：

     ```json
     {"DEEPSEEK_API_KEY": "你的 DeepSeek 密钥", "DASHSCOPE_API_KEY": "你的百炼密钥"}
     ```

   DeepSeek 用于讲稿和双人对话；百炼 `DASHSCOPE_API_KEY` 用于 Qwen3-TTS 和万相数字人。没有 Key 时主程序会给出中文提示或退回本地规则，不会把密钥写进代码。

7. 启动服务：

   ```bash
   python app.py
   ```

   浏览器打开 <http://127.0.0.1:8899>。

8. 运行测试：

   ```bash
   python -m pytest -q
   ```

   当前 **155 项全部通过**。pytest 只收集 `tests/` 下的测试，避免运行数据目录中的云端实验脚本。

---

## 五、页面与使用流程

主屏幕左侧常驻“主页 / 素材 / 讲稿 / 声音 / 数字人 / 成片 / 设置”；双人、课堂、控制台、大屏从侧边栏或首页进入。

### 1. 单人链路（底层能力）

上传照片、可选录音和讲解文字 → 生成讲稿 → 选择音色生成语音 → 生成 512×640 形象视频 → 合成 1280×720 成片。单人页语音目前支持 edge-tts 和 Windows 系统语音，未接百炼。

### 2. 双人链路

在“双人”页为 A、B 分别选择照片、名字和音色，生成一问一答的对话、双人语音和两段形象视频，最后合成双人成片。说话方显示彩色边框并动嘴，另一方保持静听。支持“双教师”和“一师一生”两种模式，默认 A 为 `qwen:Ethan`、B 为 `qwen:Serena`；也支持新闻主播、芊悦或 edge/system 音色。百炼不可用时 `auto` 会自动降级并给出中文提示。

### 3. 课堂编排与控制台

“课堂”页是 SCC 双师课堂编排 MVP：课题与冲突点、双师立场卡、六拍时间轴、投票分支和提词卡。可载入 0.999… 示例，也可按三次函数课堂片保存六拍编排；每拍记录在成片中的 `clip_start/clip_end`。

“课堂控制台”提供计时、开始/暂停、上一/下一环节、提词卡、播放/暂停/重播数字人视频、投票分布与分支建议、运行日志导出、重置和紧急降级；“大屏”只显示成片、课题和当前环节，两个窗口通过 BroadcastChannel 同步。

### 4. 课堂样片（100 秒）

“成片”页的“课堂样片”区展示 `classroom_sample_100` 的 100 秒双师课堂片、五步流水线、20 条分镜和万相任务号，并可调用 `POST /api/classroom/sample/render` 用已有镜头重渲染，不调用云端。对应接口：

- `GET /api/classroom/sample`
- `POST /api/classroom/sample/render`

### 5. 成片页

成片页展示当前最新作品、封面、历史和“课堂样片”。`state.works` 中记录每条成片的标题、路径、时长、类型和备注；同名同文件的重复记录会自动去重。

---

## 六、M4 智能白板与浅色双师 30 秒成片

这是当前的 M4 演示方案，脚本都在 `data/board/` 下，属于**独立实验流水线**，还没有接进 `talkingme/` 和前端。

### 流程

1. **验算**
   ```bash
   python data/board/verify_math.py
   ```
   生成 `data/board/verify_report.json`，覆盖第 11～20 句的恒等变形、求导、驻点、极值、参数范围和端点讨论；当前 `passed: true`。

2. **净底人物板**
   `data/board/clean_plates/person_a.png`、`person_b.png` 由透明人物素材 `person_a3.png`、`person_b3.png` 合成到纯灰 1024×1536 底上，避免从课桌/讲台实景硬抠。

3. **重生成说话片段**
   ```bash
   python data/board/run_wan_clean.py
   ```
   用纯灰底人物板和第 12～18 句台词，逐条调用 `wan2.2-s2v` 720P，输出 `data/board/clips_clean/line_12.mp4` ～ `line_18.mp4`（720×1048、30fps）。任务号、耗时和状态记录在 `data/board/wan_clean_report.json`，支持断点续跑。

4. **生成倾听 loop**
   ```bash
   python data/board/run_wan_listen.py
   ```
   用同一人物板 + 4 秒静音生成 `data/board/loops/listen_a.mp4`、`listen_b.mp4`（约 3.8 秒，闭嘴、轻微呼吸/眨眼）。文件缺失时可用任意 16k 单声道 4 秒静音 WAV 重新生成。

5. **合成浅色教室成片**
   ```bash
   python data/board/make_m4_duo_clean_light_30s.py
   ```
   输出 `data/board/out/m4_board_duo_clean_light_30s.mp4` 和封面 `m4_board_duo_clean_light_30s_poster.jpg`。

### 当前成片规格

- 30.8 秒、1280×720、25fps、H.264 + AAC，约 4.1 MB
- 内容：第 12～18 句；B 开头“右边记作 g(x)”，A 求导、极值，B 收在“-2<a<2，端点不能取等号”
- 画面：浅色虚拟教室背景，白板居中；沈知远左、苏明玥右；说话方播放新生成的万相口型，另一方播放倾听 loop
- 板书：`f(x)`、`a=x³-3x`、`g(x)`、`g'(x)`、极值、水平线 `y=a`、结论 `-2<a<2` 逐笔出现
- 字幕：深色圆角字幕条；右上角“AI 生成 · 本人授权”
- 声音：复用 100 秒片的百炼语音，句间混入约 -41dB 环境床，峰值 -5.8dB 无削波

### 净底抠像做法

- 从同一角色的多个说话首帧 + 倾听 loop 首帧取并集遮罩，`rembg` alpha matting，向外扩 2px 后再向内收 1px，去掉浅色背景上的白边；
- 说话方与倾听方共用同一遮罩、同一目标高度（600px）和同一站位，避免换机位跳变；
- 倾听 loop 正放/倒放循环，并加 0.4% 呼吸缩放；
- 教师阴影、白板阴影都改为浅色背景下的低透明度软阴影；
- 片头片尾用白场淡入淡出。

### 说明

- 这组脚本使用绝对路径 `E:/shuziren`，移动目录后需要改脚本顶部的 `ROOT`；
- 重跑万相会产生云端费用：当前净底版共 9 个任务（7 条说话 + 2 条倾听 loop），约 16 分钟，费用以阿里云实际账单为准；
- 成片已登记到 `data/state.json` 的 `works`，可在成片页直接播放；但 M4 的**白板编排、净底生成、倾听 loop**还没有对应 FastAPI 接口和页面按钮。

---

## 七、各模块技术说明

### `talkingme/script.py`

通过 `urllib` 调用 DeepSeek OpenAI 兼容接口（`https://api.deepseek.com/chat/completions`，模型 `deepseek-flash`），JSON 输出讲稿、要点和双人对话；按目标时长和约 4 字/秒约束长度；对模型输出做裁剪、去重和数字校验。没有密钥时用本地规则兜底。

### `talkingme/voice.py`

- `librosa.pyin` 提取录音基频，估算音高和语速；
- 双人语音支持百炼 `qwen3-tts-flash` 四个音色：晨煦、苏瑶、新闻主播、芊悦；按句切换说话人，按字符计费；
- `auto` 模式优先百炼或 edge-tts，失败后退回 `pyttsx3` Windows 系统语音，并用音高区分 A/B；
- 统一转 16kHz 单声道 PCM WAV，按 0.3 秒停顿拼接，生成逐句字幕时间轴。

### `talkingme/lipsync.py` 与 `talkingme/avatar.py`

- Pillow 按 EXIF 转正、居中裁 4:5、缩放到 512×640；
- OpenCV YuNet 检测最大人脸，人物太小时自动放大头部区域；
- Wav2Lip ONNX 在 CPU 逐帧推理 256×256（缺失时用 96×96），嘴部羽化融合回原照片；
- 缺模型、检测失败或照片不可用时退回“轻微动态”（语音 RMS 驱动缓慢推近）；
- RGB 帧通过管道交给 FFmpeg 编码为与语音等长的无声 MP4。

### `talkingme/wan.py`

调用阿里云百炼 `wan2.2-s2v`（480P/720P）。单段音频不超过 20 秒，按静音处分段、逐段生成后拼接；图片/音频经 DashScope SDK 上传到临时 OSS，凭证过期自动换新重试；每段输出比输入短约 0.2 秒，按音频时长补尾帧。把 `AllocationQuota.FreeTierOnly` 等错误翻译成中文提示。

### `talkingme/compose.py`

Pillow 绘制 1280×720 浅灰背景、标题/要点卡片、右上角“AI 生成 · 本人授权”和逐句字幕 PNG；FFmpeg `filter_complex` 叠加数字人视频、字幕并混入语音，输出 H.264 + AAC MP4。支持单人和双人成片。

### `talkingme/classroom.py`

SCC 双师课堂编排：课题、冲突点、双师立场卡、六拍时间轴、投票分支、提词卡；内置 0.999… 示例和双人对话预设；`validate` 负责清洗输入并保留 `clip_start/clip_end`。

### `talkingme/sample.py`

读取 `data/classroom_sample_100` 的 timeline、万相报告、语音和产物，返回五步流水线、20 条分镜、文件路径与统计；`render()` 用已有镜头重跑 `render_100s.py`，不调用云端。

---

## 八、素材、隐私与合规

- 素材库内置 4 张 AI 生成的虚构人物头像：沈知远、苏明玥、林一诺、周子墨，由公开生图服务 Pollinations 生成，仅用于演示，不是真实人物。正式发布前请确认服务条款，或替换成本人或已获明确授权的照片和素材。
- 当前 M4 净底板由上述虚构人物的透明素材合成；演示中不得表述为真人授权。系统本身支持上传本人的授权照片和录音。
- 只使用本人或已获明确授权的照片、录音来生成数字人；成片右上角固定标注“AI 生成 · 本人授权”。
- 默认本地模式不上传照片和录音；使用 DeepSeek 时只发送讲稿文字；使用百炼 Qwen3-TTS 时发送合成文本；使用万相时图片和按角色切分的音频会发送到阿里云 DashScope。
- `data/secrets.json` 为本地明文密钥文件，依赖“不提交、不暴露 `data/`”保护；不要把 `data/`、密钥或学生个人信息发给外部。
- M5 的互动内容和互动镜头进入课件前必须经教师确认；学习记录只用于教学改进，涉及学生数据时要知情同意并匿名化。

---

## 九、已知不足

- **M4 还没有产品化**：`data/board/` 是独立脚本，没有 `talkingme` 模块、FastAPI 接口、前端页面和 pytest 覆盖；脚本内是绝对路径。
- **M5 目前只有三次函数样课**。互动题目随课件固定，教师编辑和学习平台对接仍待开发。
- **当前 30 秒版不是完整课**：人物全程在两侧，没有按完整课的“推演段人物撤出、对话段出镜”规则做切换；总时长只有 30.8 秒。
- **人物是半身/腰以上**：净底板是透明人物素材合成到纯灰底，不是全身站在板边；要全身版需要换全身底板重新生成。
- **倾听 loop 只有 3.8 秒**：正放/倒放循环，并用 0.4% 呼吸缩放避免死帧；长时间听讲仍可能看出循环。
- **云端费用与排队**：万相和百炼按量计费，任务耗时随队列变化；本次 9 个任务约 16 分钟，实际费用以账单为准。
- **板书渲染能力有限**：支持 text / formula / plot / hline / card；还没有知识结构图、互动探究页和完整课例的分段撤人。
- **单人页未接百炼**：单人链路仍使用 edge-tts / 系统语音；0.999… 的 55.6 秒长片没有用百炼重跑。
- **长任务同步执行**：生成语音、形象和成片仍在请求线程里完成，没有任务队列、后台进度和取消。
- **单机单用户**：没有登录和权限控制，只适合本机演示，不应直接暴露到局域网或公网。
- **口型质量受模型限制**：本地 Wav2Lip 只有下半张脸随语音变化，没有眨眼、手势和头部姿态；万相效果更好但依赖云端。

---

## 十、下一步路线

1. **M4 产品化**
   - 把净底生成、倾听 loop、浅色合成、板书渲染抽成 `talkingme/board.py`；
   - 增加 FastAPI 接口和前端“白板成片”入口，自动登记到 `state.works`；
   - 用一节课 20～40 句做完整版，执行“推演段人物撤出、对话段出镜”的镜头规则；
   - 增加知识结构图、函数图像和互动探究页。

2. **M5 可参与的微课**
   - 补数字学生角色（素材库已有林一诺/周子墨，需绑定声音和互动镜头）；
   - 将现有三项互动和 4 道课末测验接入教师编辑流程；
   - 打包独立交互式课件：单独打开、iframe 嵌入、学习平台/SCORM；
   - 记录首答、提示后答、提示次数和完成度，明确“能说明/不能说明”的边界。

3. **课堂与数据**
   - 课堂控制台接入学生作答和环节完成度；
   - 形成教师可见的学情看板，而不是只播放视频。

4. **成本与体验**
   - 静音分段跳过、云端结果缓存、已有镜头复用；
   - 保持本地 Wav2Lip 兜底，控制每条成片的单位成本。

---

## 十一、相关文档与记录

- `data/m4_text.txt`：教材模块四《智能电子白板》提取文本
- `data/m5_text.txt`：教材模块五《可参与的微课》提取文本
- `.workbuddy/memory/MEMORY.md`：产品定位、镜头规则、板书与验算纪律
- `聊天记录-2026-11-24.txt`：双人、百炼、万相接入手记
- `data/board/verify_report.json`：三次函数台词验算记录
- `data/board/wan_clean_report.json`、`wan_listen_report.json`：净底重生成任务记录
- `data/classroom_sample_100/wan_batch_report.json`：100 秒课堂片的万相任务记录
