# KachaNote (VNote)

> 面向视频知识分享场景的 AI 图文笔记系统：把「PPT / 屏幕共享 + 讲解」自动转化为**图文穿插、带可开关时间戳的交互式 HTML 笔记**，同时结构化保存逐字稿、字幕与高清关键帧截图。

针对 **macOS (Apple Silicon)** 深度优化，支持本地运行语音识别与 Apple Vision OCR，数据留在本地。

---

## 核心特性（Phase 1 稳定版）

- **Bilibili 视频一键下载**：内置 `vnote download`（封装开源 `yt-dlp` + `ffmpeg`），自动合并 DASH 音视频流为 MP4，并保存 `.meta.json` 元数据（标题、UP 主、时长与原链接）。
- **智能关键帧自动截图**：
  - 基于 `1 - SSIM` 的 `STABLE / CHANGING` 稳定帧状态机，避免截到翻页动画半成品。
  - 支持 `min_gap` 防抖、全局 `dHash` 回翻去重（标注「回到第 N 页」）、PPT 渐进动画（`build_update`）原地替换、动态演示画面定时采样。
  - 支持三档灵敏度预设（`low` / `mid` / `high`），以及自定义 ROI 裁剪与遮罩（避开讲者摄像头小窗）。
- **中英混杂语音识别优化**：
  - **PPT OCR 术语引导**：先提取关键帧，调用 macOS 原生 **Apple Vision OCR**（`ocrmac`，本地免费、约 0.5 秒/张）自动抽取视频标题与 PPT 中的英文/中英专业术语。
  - **双本地 ASR 引擎**：
    - `whisper`（默认）：`mlx-whisper`（`large-v3-turbo`，Apple Silicon GPU 加速），自动注入 PPT 术语表 `initial_prompt` + 防长视频复读配置，中英混杂表现优异。
    - `funasr`：本地 `paraformer-zh` + `fsmn-vad` + `ct-punc`，支持动态热词注入。
- **可选 LLM 术语校对（Slide-OCR Grounded）**：
  - 开启 `--llm` 后，按当前页面对应的 PPT OCR 文字 + 全局术语表批量校对逐字稿，精准修正 ASR 同音字与专有名词误识别（如 `VRM → VLM`、`巨神智能 → 具身智能`、`bonding box → bounding box`），原始文本完整保留在 `text_raw` 字段，接口兼容任意 OpenAI 格式 API（OpenAI / DeepSeek / 通义千问 / 本地 Ollama 等）。
- **交互式离线 HTML 展示页 + 结构化另存**：
  - `index.html`：无外部 CDN，双击即开；左侧关键帧缩略图目录、正文图文按时间轴穿插、**一键显示/隐藏时间戳**（状态记忆）、点击截图灯箱放大（支持键盘左右键切换）、全文搜索高亮、打印友好。
  - 同时输出 `transcript.md`、`transcript.srt`、`data/*.jsonl`、`images/*`，支持 `vnote render` 随时重新渲染或后补 LLM 校对，无需重跑识别。

---

## 系统要求与安装

- macOS 13+（推荐 Apple Silicon M1/M2/M3/M4，16GB+ 内存）
- Python 3.11 / 3.12（通过 `uv` 管理）
- `ffmpeg`

```bash
# 1. 安装基础依赖
brew install ffmpeg uv

# 2. 克隆仓库并安装 Python 环境
git clone https://github.com/ZZZRamsey/KachaNote.git
cd KachaNote
uv sync --python 3.12 --extra dev
```

---

## 快速上手

### 1. 下载 Bilibili（或 yt-dlp 支持的其他平台）视频
```bash
uv run vnote download "https://www.bilibili.com/video/BV1S6xY65EM8/" -o samples

# 如需解锁 1080P+ / 会员画质，可读取本地浏览器 Cookie：
uv run vnote download "<url>" -o samples --cookies-from-browser chrome
```

### 2. 离线生成图文逐字稿 HTML
```bash
# 默认使用 MLX-Whisper (large-v3-turbo) + Apple Vision OCR 自动抽术语
uv run vnote offline samples/<video>.mp4 -o output

# 切换为 FunASR 引擎 / 调整截图灵敏度 (low | mid | high) / 图片内嵌单文件
uv run vnote offline samples/<video>.mp4 -o output --asr funasr --sensitivity high --embed-images
```

### 3. 开启 LLM 术语校对（解决 VLM/VRM 等同音专词）
支持任意 OpenAI 兼容接口，默认读取 `OPENAI_API_KEY` 环境变量（可在配置文件中自定义 `api_key_env` / `base_url` / `model`）：

```bash
export OPENAI_API_KEY="sk-..."

# 方式 A：离线处理时直接开启校对
uv run vnote offline samples/<video>.mp4 -o output --llm --llm-model gpt-4o-mini

# 方式 B：对已有会话单独做 LLM 校对并重新渲染（不重跑语音识别与抽帧）
uv run vnote render output/<session_id> --llm --llm-model deepseek-chat --llm-base-url https://api.deepseek.com/v1
```

---

## 输出目录结构

```text
output/20261207-0127_视频标题/
├── index.html              # 交互式图文展示页面（双击浏览器打开）
├── transcript.md           # 图文混排 Markdown 逐字稿（方便导入 Obsidian/Notion）
├── transcript.srt          # 标准 SRT 字幕文件
├── data/
│   ├── session.json        # 会话元数据、已覆盖时间区间与配置快照
│   ├── segments.jsonl      # 逐句逐字稿（含精确时间戳与 text_raw 原文）
│   ├── screenshots.jsonl   # 关键帧记录（含 dHash、替换关系与 ocr_text）
│   └── events.jsonl        # 流水线事件日志
└── images/
    ├── s0001_00-00-01.jpg
    └── ...
```

---

## 配置文件

参考 [config.example.yaml](config.example.yaml)，可通过 `-c config.yaml` 传入自定义配置（所有阈值均由配置驱动，支持指定自定义 `hotwords.txt`、ROI 区域、遮罩区域以及 LLM 参数）。

---

## 开发测试

```bash
uv run pytest -v
```

---

## 路线图

- [x] **Phase 1（已完成）**：离线视频全流程（Bilibili 下载、稳定帧关键帧提取、Apple Vision OCR 自动抽术语、MLX-Whisper / FunASR 双 ASR、可选 LLM 术语校对、HTML/MD/SRT 渲染）。
- [ ] **Phase 2**：macOS 实时伴随模式（原生 Swift `ScreenCaptureKit` 锁定窗口采集画面+音频，切屏不中断、自动暂停检测、断点续录 `--resume`）。
- [ ] **Phase 3**：Chrome 浏览器同步扩展（精准监听 `play/pause/seeking` 与倍速，`IntervalSet` 实现回跳零重复与跳过区间标记）及菜单栏 App 打包。

详细架构与设计规格见 [DESIGN.md](DESIGN.md)。
