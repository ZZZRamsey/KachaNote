# VNote：视频知识分享 → 逐字稿 + 关键截图 系统设计文档

> 本文档是给 AI 编码助手看的**实现规格书**。照此实现即可，凡未写明之处按“最简单可行”原则处理，并在 README 中记录决策。

---

## 0. 一句话目标

在 macOS 上，把一段“分享者共享屏幕(PPT 等) + 讲解”的视频，变成一个 **HTML 页面**：逐字稿（可显示/隐藏时间戳）中穿插关键位置的截图；同时把逐字稿、截图、元数据以结构化文件另存。

支持两种模式：
- **离线模式**：输入一个视频文件。
- **实时(陪看)模式**：后台运行，用户和软件一起看视频。用户暂停→软件停止记录；切屏→不影响；拖动进度条→往回跳的部分不重复记录，往前跳的部分留下“跳过”标记。只要视频在播放就持续记录。

---

## 1. 需要你（用户）提前准备的东西

### 1.1 硬件 / 系统
| 项目 | 要求 | 说明 |
|---|---|---|
| Mac | Apple Silicon（M1 及以上）推荐，内存 ≥16GB | Intel Mac 也能跑，但本地语音识别会慢 2~5 倍 |
| macOS | ≥ 13 Ventura，推荐 14/15 | 实时模式依赖 ScreenCaptureKit 的“窗口画面 + 应用音频”采集（13+ 才有音频采集） |
| 磁盘 | 预留 ≥10GB | 语音模型约 1~3GB，每小时会话截图约 50~200MB |

### 1.2 软件（一次性安装）
```bash
xcode-select --install          # Swift 编译器（实时采集辅助程序要用）
brew install ffmpeg uv          # ffmpeg 解码视频；uv 管理 Python
```
- Python 3.11（由 uv 自动安装）
- Google Chrome（若使用“浏览器同步插件”来精确识别暂停/拖动；强烈推荐）

### 1.3 系统权限
- **系统设置 → 隐私与安全性 → 屏幕与系统录音**：给运行本程序的终端（Terminal/iTerm/VS Code）或打包后的 App 授权。授权后需重启该终端。
- 不需要麦克风权限（我们采集的是数字音频，不经过麦克风，戴耳机也没关系）。

### 1.4 测试素材（非常重要，决定调参质量）
准备 3 个以上真实样例，放在 `samples/` 目录：
1. 一个典型 PPT 分享录屏（20~40 分钟，中文）。
2. 一个带“逐条出现动画(bullet 逐行显示)”或带讲者摄像头小窗的录屏。
3. 一个分享中途切到代码/网页演示、或 PPT 里嵌入视频的录屏。
4. （可选）为样例 1 人工标注“理想截图时间点”列表 `samples/xxx.expected.json`，例如 `[12.5, 95.0, 180.2, ...]`，用于自动评估截图召回率。

### 1.5 需要你做的决策（文档已给默认值，可不改）
| 决策 | 默认值 | 备选 |
|---|---|---|
| 语言 | 中文为主（含中英混杂） | 纯英文 → 改用 Whisper |
| 语音识别引擎 | FunASR Paraformer-zh（本地，中文效果好，带标点和时间戳） | mlx-whisper large-v3-turbo（多语言）；云端 ASR |
| 是否用大模型做后处理（润色、分章节、摘要） | 关闭 | 开启需提供 API Key（如 Anthropic `ANTHROPIC_API_KEY`） |
| 专业术语表（提高识别准确率） | 无 | 提供 `hotwords.txt`，每行一个术语，如“RAG”“向量数据库” |
| 截图灵敏度 | 中 | 低/中/高 三档预设 |

---

## 2. 总体架构

```
                  ┌────────────────────────── 离线模式 ───────────────────────────┐
  video.mp4 ──►   │ ffmpeg/PyAV 解码  →  音频流(16k mono) + 帧流(2fps)             │
                  └──────────────────────────────┬────────────────────────────────┘
                                                 │ (统一的 MediaChunk 事件，带“媒体时间”)
                  ┌────────────────────────── 实时模式 ───────────────────────────┐
  播放窗口 ──►    │ Swift 辅助程序(ScreenCaptureKit) → 窗口画面 + 应用音频          │
  Chrome插件 ──►  │ WebSocket: currentTime / paused / seeking / playbackRate       │
                  │ PlaybackClock：把“墙钟时间”映射成“视频媒体时间”，并判断是否该记录 │
                  └──────────────────────────────┬────────────────────────────────┘
                                                 ▼
                         ┌──────────── 核心流水线(Python) ────────────┐
                         │ CoverageFilter：已记录区间 → 丢弃重复片段     │
                         │ ASR 线程：VAD 切句 → 识别 → TranscriptSegment │
                         │ Vision 线程：帧差/稳定检测 → Screenshot       │
                         │ Storage：增量写 jsonl + 图片（崩溃可恢复）    │
                         └──────────────────────┬──────────────────────┘
                                                ▼
                         Renderer(Jinja2) → index.html + transcript.md/srt/json
                         （可选）LLM 后处理：润色/分章/摘要
```

**核心设计原则**：所有数据都以“**视频媒体时间**（秒，float）”为主时间轴。离线模式下媒体时间 = 视频 PTS；实时模式下由 PlaybackClock 计算。这样暂停、拖动、去重、截图与逐字稿对齐全部统一处理。

---

## 3. 技术选型

| 模块 | 选型 | 理由 |
|---|---|---|
| 主语言 | Python 3.11 + uv | 生态最好（ASR/CV） |
| 视频解码 | PyAV（或 ffmpeg 子进程） | 精确 PTS |
| 屏幕+音频采集 | 自写 Swift CLI `sck-capture`（ScreenCaptureKit） | 可采集**单个窗口**（被遮挡也能采到，切屏不影响），可只采该应用的声音，可隐藏鼠标指针 |
| 播放状态同步 | Chrome 扩展（Manifest V3）+ 本地 WebSocket | 能拿到 `<video>` 的真实 currentTime、暂停、拖动、倍速 |
| VAD | FunASR fsmn-vad（或 silero-vad） | 切句 |
| ASR | FunASR `paraformer-zh` + `ct-punc`（离线）；实时可同样用分段离线识别 | 中文准确、带标点、时间戳，支持热词 |
| ASR 备选 | `mlx-whisper`（large-v3-turbo） | Apple Silicon 加速，多语言 |
| 图像差异 | OpenCV + scikit-image(SSIM) + imagehash(dHash) | 轻量够用 |
| OCR(可选) | Apple Vision（`ocrmac` 包） | 本地、免费、中文好；用于判断“内容增量”和页面检索 |
| 数据模型 | pydantic v2 | 校验 + 序列化 |
| 渲染 | Jinja2 生成单页 HTML（原生 JS/CSS，无框架） | 离线可打开 |
| CLI | typer | |
| 可选后处理 | Claude API（`claude-sonnet-5-5`） | 润色、章节标题、摘要；默认关闭 |

---

## 4. 项目结构

```
video-notes-ai/
├── pyproject.toml
├── config.example.yaml
├── README.md
├── vnote/
│   ├── cli.py                 # typer 入口
│   ├── config.py              # 读取 yaml，提供默认值与三档灵敏度预设
│   ├── models.py              # pydantic 数据模型（见 §6）
│   ├── timeline.py            # IntervalSet、PlaybackClock
│   ├── storage.py             # 会话目录、jsonl 增量写、恢复
│   ├── pipeline.py            # 编排：线程 + 队列
│   ├── sources/
│   │   ├── offline.py         # 视频文件 → MediaChunk
│   │   ├── live_capture.py    # 启动并读取 sck-capture 输出
│   │   └── browser_sync.py    # WebSocket 服务器，接收 Chrome 扩展事件
│   ├── asr/
│   │   ├── base.py            # ASREngine 接口
│   │   ├── vad_segmenter.py
│   │   ├── funasr_engine.py
│   │   └── whisper_engine.py
│   ├── vision/
│   │   ├── preprocess.py      # 缩放、灰度、ROI 裁剪、遮罩
│   │   ├── detector.py        # 截图状态机（见 §8）
│   │   └── ocr.py             # 可选
│   ├── render/
│   │   ├── html.py
│   │   ├── markdown.py / srt.py
│   │   └── templates/report.html.j2
│   └── postprocess/llm.py     # 可选
├── capture-helper/            # Swift Package：sck-capture
│   ├── Package.swift
│   └── Sources/sck-capture/main.swift
├── browser-extension/         # Chrome MV3 扩展
│   ├── manifest.json
│   ├── content.js
│   └── background.js
├── samples/                   # 测试视频（不入库）
└── tests/
```

---

## 5. 命令行接口

```bash
# 离线
vnote offline talk.mp4 -o ./output [--asr funasr|whisper] [--sensitivity low|mid|high] [--embed-images]

# 列出可采集窗口（实时模式先用这个找窗口）
vnote windows

# 实时陪看
vnote live --window <window_id | "标题关键字"> -o ./output \
           [--sync browser|auto] [--title "某某分享"]
#   --sync browser：配合 Chrome 扩展，精确暂停/拖动/去重（推荐）
#   --sync auto   ：任何播放器（腾讯会议回放、IINA、QuickTime 等），靠内容判断（见 §7.3）
#   Ctrl+C 结束 → 自动生成 HTML

# 对已有会话重新渲染（可改模板/开关，不重新识别）
vnote render ./output/<session_id> [--llm]

# 会话中途崩溃后继续
vnote live --resume ./output/<session_id> ...
```

---

## 6. 数据模型与输出目录

### 6.1 输出目录
```
output/<session_id>/            # session_id = 20261205-1430_<标题slug>
├── index.html                  # 展示页面（默认引用 images/ 相对路径；--embed-images 时内嵌 base64 成单文件）
├── transcript.md               # 纯文本逐字稿(带时间戳)
├── transcript.srt
├── data/
│   ├── session.json            # 会话元数据 + 已覆盖区间
│   ├── segments.jsonl          # 逐句逐字稿（增量追加）
│   ├── screenshots.jsonl       # 截图记录（增量追加，含替换关系）
│   └── events.jsonl            # 播放事件日志（暂停/拖动/恢复），便于调试
└── images/
    └── s0007_00-12-34.jpg      # 编号_媒体时间
```

### 6.2 模型（pydantic）
```python
class TranscriptSegment(BaseModel):
    id: int
    start: float              # 媒体时间(秒)
    end: float
    text: str
    words: list[tuple[str, float, float]] | None = None  # 可选字级时间戳
    confidence: float | None = None
    slide_id: int | None = None      # 属于哪张截图之后（渲染时计算也可）

class Screenshot(BaseModel):
    id: int
    t: float                  # 该画面首次稳定出现的媒体时间（用于插入位置）
    t_captured: float         # 实际保存这一帧的媒体时间（构建动画时可能晚于 t）
    file: str                 # images/ 下的相对路径
    dhash: str
    reason: Literal["new_scene", "build_update", "dynamic", "manual"]
    replaces: int | None = None      # build_update 时替换了哪一张
    revisit_of: int | None = None    # 与之前某张几乎相同（回翻 PPT），不保存新图
    ocr_text: str | None = None

class Session(BaseModel):
    id: str
    title: str
    mode: Literal["offline", "live"]
    source: str               # 文件路径 / 窗口标题 / 页面 URL
    created_at: datetime
    covered: list[tuple[float, float]]   # 已记录的媒体时间区间(已合并)
    skipped: list[tuple[float, float]]   # 用户往前跳过的区间
    config_snapshot: dict
```

所有写入都是**追加 jsonl + 定期 flush**，结束时再写 `session.json`；`--resume` 时读回 jsonl 恢复状态。

---

## 7. 实时模式详细设计（最难的部分）

### 7.1 采集：Swift 辅助程序 `sck-capture`
- `sck-capture list` → 输出 JSON 数组：`[{window_id, app_name, bundle_id, title, width, height}]`。
- `sck-capture run --window-id N --fps 2 --sock /tmp/vnote.sock`：
  - 用 `SCContentFilter(desktopIndependentWindow:)` 采集**单个窗口**：窗口被其他窗口遮挡、用户切到别的 App 时仍能采到画面（**窗口最小化时采不到**，需在 README 提醒）。
  - `SCStreamConfiguration`：`capturesAudio = true`、`excludesCurrentProcessAudio = true`、`sampleRate = 16000`、`channelCount = 1`、`showsCursor = false`、`minimumFrameInterval = 1/fps`、输出宽度上限 1920。
  - 输出走 Unix Domain Socket，消息格式：`[1字节类型 'A'|'V'|'E'][8字节 double: 主机单调时钟秒][4字节长度][payload]`
    - `A`：int16 PCM 16kHz mono
    - `V`：JPEG（质量 90）
    - `E`：JSON 事件（窗口关闭、权限错误等）
- Python 端 `live_capture.py` 负责启动子进程、重连、把每条消息打上主机时间戳交给 PlaybackClock。
- **降级方案**（若 Swift 实现受阻）：BlackHole 虚拟声卡 + `ffmpeg -f avfoundation` 采集整个屏幕。仅作为备选，不作为主路径。

### 7.2 播放状态同步：Chrome 扩展（`--sync browser`，推荐）
- `content.js` 注入所有页面，找到页面中**正在播放的、面积最大的** `<video>`（含 iframe，`all_frames: true`），监听 `play / pause / seeking / seeked / ratechange / timeupdate`，并每 500ms 发送心跳：
  ```json
  {"type":"tick","url":"...","tabVisible":true,"currentTime":123.45,"paused":false,"rate":1.0,"wall":1733380000.123}
  ```
- `background.js` 通过 WebSocket 连接 `ws://127.0.0.1:8765`（Python `browser_sync.py` 提供），断线自动重连。
- `tabVisible=false`（用户在**同一窗口**切换了标签页）时：画面不可信 → **暂停截图**，但音频仍可记录（声音还在播放）。README 建议用户把视频放在单独的浏览器窗口。

### 7.3 PlaybackClock：墙钟 → 媒体时间
输入：采集数据的主机时间戳 `h`；输出：`(media_time, should_record)`。

**browser 模式**：用最近一次心跳 `(wall_i, currentTime_i, rate_i, paused_i)` 线性外推 `media = currentTime_i + (h - wall_i) * rate_i`。
- `paused` → `should_record = False`（软件“停止运行”：不送 ASR、不截图，只保持监听）。
- 检测到 `seeking`/时间跳变（|实际 - 外推| > 2s）→ 结束当前 ASR 句子（flush VAD 缓冲），记录事件。
- 倍速 ≠ 1：音频仍照常识别（1.5x 以内识别率可接受），时间戳按媒体时间记录。>2x 时在 HTML 顶部给出提示“部分内容以高倍速播放，识别准确率可能下降”。

**auto 模式**（任意播放器，无扩展）：
- 媒体时间 = 累计“活跃时间”（墙钟减去判定为暂停的时长），即“会话时间”。
- 暂停判定：音频 RMS < 阈值 且 画面完全静止，持续 ≥ 3s → 视为暂停；任一恢复 → 继续。（暂停时本来就没有新内容，这一步主要是让时间轴不出现大段空白。）
- 回跳去重靠**内容判断**（§7.4 方法 B）。

### 7.4 去重：已覆盖区间 CoverageFilter
**方法 A（browser 模式，精确）**：
- 维护 `IntervalSet covered`（已记录的媒体时间区间，自动合并）。
- 每个音频/画面 chunk 若其媒体时间落在 `covered` 内 → 丢弃；落在未覆盖区 → 送入流水线，并在 ASR 句子成功产出后把 `[start,end]` 并入 `covered`。
- 边界处理：从已覆盖区进入未覆盖区时，向前多取 1s 音频作为上下文，识别后**只保留** `start >= 边界 - 0.3s` 的字（用字级时间戳裁剪），避免半句重复。
- 往前跳（跳过的区间）记入 `skipped`，HTML 中显示一行灰色提示“⏭ 跳过 12:30 – 15:00”。用户之后若回头看了这段，自然会补上，渲染时按媒体时间排序插入正确位置。

**方法 B（auto 模式，基于内容）**：
- 文本：新产出的句子与最近 N=200 句已有文本做 `rapidfuzz.fuzz.partial_ratio`，> 88 视为重复 → 进入“重放状态”，丢弃；连续 3 句不匹配 → 退出重放状态，恢复记录。
- 截图：dHash 与全部已有截图比较，距离 ≤ 6 → 不保存新图（记为 revisit）。
- auto 模式下不保证顺序与原视频一致，按记录顺序展示即可（README 说明限制）。

### 7.5 并发模型
- 采集读取线程 → `PlaybackClock` → 两个有界队列：`audio_q`、`frame_q`。
- ASR 工作线程（模型常驻内存）；Vision 工作线程。
- 队列满时：帧队列丢弃旧帧（只保留最新）；音频队列不能丢，ASR 落后时在终端打印警告延迟。
- 实时延迟目标：逐字稿落后播放 ≤ 10s。

---

## 8. 自动截图算法（离线、实时共用）

### 8.1 预处理
1. 采样：2 fps（可配置）。
2. 缩放到宽 640、灰度化，用于比较；**原图**保留用于保存。
3. ROI：默认整帧；配置项 `vision.roi = [x, y, w, h]`（比例 0~1）可裁掉播放器控制条/会议软件边框；`vision.masks` 可遮掉讲者摄像头小窗区域（遮罩区域在比较时置零，保存时保留原样）。
4. （进阶，可选）自动 ROI：统计前 60 秒各像素的方差，找出变化最多的大矩形作为内容区。

### 8.2 状态机
```
状态：STABLE（画面稳定） / CHANGING（正在变化）
d(a,b) = 1 - SSIM(a, b)               # 0 表示完全相同

每来一帧 f：
  STABLE:
    if d(f, last_stable) > T_change(0.04):   → CHANGING, change_start = t
  CHANGING:
    if 连续 stable_secs(1.0s) 内相邻帧 d < T_still(0.01):
        S = 当前帧, 进入 STABLE, 执行 decide(S)
    elif 持续变化时长 > dynamic_secs(15s) 且距上次截图 > 30s:
        保存一帧 reason="dynamic"（PPT 内嵌视频/演示操作）
```
### 8.3 decide(S)：与上一张已保存截图 C 比较
| 条件 | 动作 |
|---|---|
| 距上次截图 < min_gap(2s) | 先挂起，2s 后用最新稳定帧再判断（防止快速翻页时截到中间页；快速连续翻页只截最后停留的那页） |
| S 与**任一**已有截图 dHash 距离 ≤ 6 | revisit：不存图，记录 `revisit_of`（HTML 中可显示“回到第 N 页”小标签，可配置不显示） |
| d(S, C) > T_slide(0.25) 或 dHash 距离 > 12 | **new_scene**：保存 S |
| 介于之间，且 S 相对 C 是“内容增加”（边缘像素数增加 > 5%，且 C 中的边缘有 ≥ 90% 在 S 中仍存在；若开 OCR，则 C 的文字 ⊂ S 的文字） | **build_update**：逐条出现的动画 → 用 S 替换 C 的图片（保留 C 的 `t` 作为插入位置），`replaces=C.id` |
| 其他（鼠标、高亮、小动画） | 忽略 |

### 8.4 三档灵敏度预设
| 参数 | low | mid(默认) | high |
|---|---|---|---|
| T_change | 0.06 | 0.04 | 0.02 |
| T_slide | 0.35 | 0.25 | 0.15 |
| stable_secs | 1.5 | 1.0 | 0.6 |
| build_update 开启 | 是 | 是 | 否（每次增量都存新图） |

### 8.5 “重要性”判断（可选增强，默认关闭）
- OCR 文字数 < 3 且 画面接近纯色 → 视为过渡页/黑屏，不保存。
- `vision.vlm_filter: true` 时，对候选截图调用多模态大模型判断“是否包含有信息量的内容”，并生成一句图片说明（alt 文本）。

### 8.6 离线模式额外优化
- 先用 `ffmpeg -vf "select='gt(scene,0.1)'"` 或 PyAV 跳帧快速找候选区域，只在候选附近做 2fps 精细分析（可选，用于加速长视频）。
- 截图时间 `t` 取画面首次稳定时刻，因此截图会插在讲者开始讲这一页的位置。

---

## 9. 语音识别

### 9.1 离线模式
- `ffmpeg -i in.mp4 -ac 1 -ar 16000 -f s16le` 提取音频。
- FunASR `AutoModel(model="paraformer-zh", vad_model="fsmn-vad", punc_model="ct-punc", hotword=...)` 整段识别，输出句级 + 字级时间戳。
- 长视频：按 VAD 分段批处理，显示进度条（rich）。

### 9.2 实时模式
- VAD 流式切句：静音 ≥ 0.6s 或 句长 ≥ 20s 即切分，送 ASR 识别（“伪流式”，延迟 1~5s，准确率等同离线）。
- 每句输出立刻追加到 `segments.jsonl`。

### 9.3 文本规整
- 去掉“嗯、啊、呃”等口头语（可配置 `asr.remove_fillers: true`）。
- 段落合并规则（渲染时进行）：遇到截图边界必断段；相邻句间隔 > 2s 断段；段落 > 300 字断段。

### 9.4 接口
```python
class ASREngine(Protocol):
    def transcribe(self, pcm: np.ndarray, offset: float) -> list[TranscriptSegment]: ...
```
新增引擎只需实现此接口（便于以后换云端 ASR）。

---

## 10. HTML 展示页

单文件模板 `report.html.j2`，原生 HTML/CSS/JS，离线可打开，无外部 CDN。

**布局**
- 顶部：标题、来源、日期、总时长、截图数；工具栏。
- 左侧（宽屏时）：目录 —— 每张截图一个条目（缩略图 + 时间 + OCR 首行/LLM 标题），点击跳转。
- 正文：按媒体时间排序，`截图 → 该截图之后的段落 → 下一张截图 → ...`。

**插入规则**：截图 `t` 落在某句中间时，插在该句**之前**；每张截图带 `id="slide-N"` 锚点。

**交互功能**
- ☑ “显示时间戳” 开关：切换 `body.show-ts` class，状态存 localStorage；时间戳格式 `[00:12:34]`，每句一个（隐藏时只显示纯文本段落）。
- 点击截图 → 灯箱放大，支持左右键切换。
- 搜索框：高亮匹配文字（含 OCR 文本）。
- 离线模式且源视频可访问时（可选）：页面顶部嵌入 `<video>`，点击时间戳跳转播放。
- `⏭ 跳过区间`、`↩ 回到第 N 页` 以灰色小字展示。
- 打印样式：`@media print` 隐藏工具栏，图片不跨页。
- 中文排版：`font-family: -apple-system, "PingFang SC"; line-height: 1.8; max-width: 860px`。

**实时预览（M5 可选）**：`vnote live --serve` 起一个本地 HTTP 服务，页面每 5s 拉取增量，边看边出笔记。

---

## 11. 配置文件 `config.example.yaml`
```yaml
output_dir: ./output
asr:
  engine: funasr            # funasr | whisper
  language: zh
  hotwords_file: null       # hotwords.txt
  remove_fillers: true
  vad_max_segment_sec: 20
vision:
  fps: 2
  sensitivity: mid          # low | mid | high；下面的显式值会覆盖预设
  roi: null                 # [x, y, w, h] 比例
  masks: []                 # [[x, y, w, h], ...]
  ocr: false
  vlm_filter: false
  image_format: jpg
  image_quality: 90
  max_width: 1920
live:
  sync: browser             # browser | auto
  ws_port: 8765
  pause_silence_sec: 3
render:
  show_timestamps_default: true
  embed_images: false
  show_revisits: true
llm:
  enabled: false
  model: claude-sonnet-5-5
  tasks: [polish, chapters, summary]   # 润色不改变原意，原文保留在 json 中
```

---

## 12. 可选：大模型后处理（默认关闭）
- **润色**：逐段修正明显识别错误、补标点，**不删改含义**；原始文本保留在 `segments.jsonl` 的 `text_raw` 字段，HTML 可切换“原文/润色”。
- **分章**：以截图为边界，给每章生成标题（用于目录）。
- **摘要**：页面顶部 5~10 条要点。
- 截图可连同 OCR 文本一起提供给模型，提高术语纠错能力。
- 失败时降级为无后处理，不影响主流程。

---

## 13. 开发里程碑（请按顺序实现，每步可独立验收）

| 里程碑 | 内容 | 验收标准 |
|---|---|---|
| **M1 离线主流程** | 数据模型、storage、离线 source、FunASR、截图状态机、HTML/MD/SRT 渲染、CLI `offline`/`render` | 对 samples/ 中 30 分钟视频，在 M1 Pro 上 ≤ 10 分钟出结果；HTML 可正常打开，时间戳开关可用 |
| **M2 截图调优与评估** | `tests/eval_screenshots.py`：对比 `expected.json`，输出召回率/冗余率；ROI/遮罩/build_update | 样例 1：翻页召回率 ≥ 90%，冗余截图 ≤ 15% |
| **M3 实时采集** | Swift `sck-capture`（list/run），Python live source，auto 模式 PlaybackClock，Ctrl+C 结束生成 HTML，`--resume` | 播放 10 分钟视频，期间切到其他 App、遮挡窗口，结果完整；逐字稿延迟 ≤ 10s |
| **M4 浏览器同步与去重** | Chrome 扩展 + WebSocket + CoverageFilter 方法 A | 手动测试脚本：播放 0–5min → 暂停 1min → 回跳到 2min 播到 7min → 跳到 12min 播到 14min。结果：覆盖 0–7、12–14，无重复句、无重复截图，显示跳过 7–12 |
| **M5 auto 模式去重 + 增强** | 方法 B 内容去重、OCR、LLM 后处理、实时预览页 | 在非浏览器播放器上回跳，重复句 ≤ 5% |
| **M6（可选）打包** | 菜单栏 App（rumps 或 SwiftUI 壳）：开始/停止、选窗口、打开结果 | 非技术用户可双击使用 |

**工程要求**
- 每个模块有单元测试：`IntervalSet`、`PlaybackClock`（模拟心跳序列，含暂停/回跳/倍速）、截图状态机（用合成图片序列测试：翻页、逐条出现、鼠标移动、内嵌视频）、渲染（快照测试）。
- 日志用 `logging`，实时模式终端用 `rich` 显示：状态（录制中/已暂停/重放跳过）、已记录时长、截图数、ASR 延迟。
- 所有阈值来自配置，不允许硬编码在逻辑里。

---

## 14. 已知限制（写入 README）
1. 播放窗口**最小化**时采不到画面；切到其他 App、被遮挡均没问题。
2. 同一浏览器窗口内切换标签页会让画面失效（插件模式会自动暂停截图）。建议视频单独开一个窗口。
3. 有 DRM 保护的视频（部分付费平台）画面可能为黑屏，此时只能记录音频。
4. auto 模式（非浏览器）下对回跳的去重是基于内容的近似判断。
5. 高倍速（>2x）播放会降低识别准确率。

---

## 15. 交给实现 AI 的启动提示词（直接复制）

```
你是一名资深 Python/Swift 工程师。请阅读本仓库中的 DESIGN.md，在 macOS（Apple Silicon）上实现其中描述的 VNote 系统。

要求：
1. 严格按 §13 的里程碑顺序实现，每完成一个里程碑：运行测试、用 samples/ 中的视频实际验证、更新 README（安装、用法、已知问题），然后停下来向我汇报验收结果，等我确认后再进入下一个里程碑。
2. 使用 uv 管理 Python 依赖；Swift 辅助程序用 Swift Package Manager 构建，并提供 `make build` 一键构建全部组件。
3. 文档中的阈值是初始值，请在 M2 中基于评估脚本调参，并把最终值写回 config.example.yaml。
4. 文档未覆盖的细节，选择最简单可行的方案，并在 README 的“设计决策”一节记录。
5. 遇到系统权限、模型下载等需要我手动操作的步骤，明确告诉我该做什么。
```
