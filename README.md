# Voxora Live

在本机把声音翻译成字幕。Live 负责采集、分段和显示，识别与翻译由 [Voxora Core](https://github.com/nikumatane/voxora-core) 完成。字幕时间以本次输入的第一个音频样本为零点。使用播放器快进时，这个时钟会继续累计。使用 PotPlayer 原生字幕的场景可查看 [Voxora Pot](https://github.com/nikumatane/voxora-pot)。

| 输入方式 | 环境 | 用法 |
| --- | --- | --- |
| 原始 PCM 管道 | macOS、Windows、Linux | `--stdin` |
| 选定应用 | macOS 13 及以上 | `--app com.apple.Safari` |
| 整个系统 | macOS 13 及以上 | `--system` |
| 已有媒体文件，提前生成 SRT | Mac 控制窗口或命令行 | 「本地文件」或 `voxora-live file` |

两种 macOS 采集模式均可搭配 `--overlay` 显示浮窗。Windows 原生采集和浮窗尚未接入。

## 本地安装

将最新的 `voxora-core` 和 `voxora-live` 两个仓库放在同一父目录，用 Python 3.12 在 Live 仓库中运行以下命令。

```sh
uv venv --python 3.12
uv pip install -e '../voxora-core[inference]' -e .
source .venv/bin/activate
voxora-live --help
```

Windows PowerShell 使用 `.\.venv\Scripts\Activate.ps1` 激活环境。Mac 版可以在窗口内下载模型，构建时不要求已安装权重。

## Mac 控制窗口

在 Apple Silicon Mac（macOS 13 或更新版本）安装 Xcode 命令行工具，完成上面的本地安装。在仓库根目录执行以下命令。

```sh
native/build-macos.sh
open "build/Voxora Live.app"
```

构建脚本默认在本机临时签名，使用本仓库的 `.venv/bin/voxora-live`，也可用 `VOXORA_LIVE` 指定其他环境的可执行文件。虚拟环境的路径会写入应用包，移动环境后需要重新构建。应用仍依赖本机的 Python 环境。

原声和目标语言菜单共用 Core 的语言目录。构建时由选定的引擎执行 `voxora-live languages --json`，将目录写入应用内的 `Contents/Resources/languages.json`。窗口启动时只读取该资源，无需额外启动 Python 查询语言。Core 增加语种后，更新相同环境中的 Core 并重新构建应用即可。

### 让更新后的应用延续授权

临时签名与具体构建绑定。即使应用名和 Bundle ID 相同，macOS 也可能拒绝将旧授权用于更新后的程序。只修改可编辑安装的 Python 代码时，一般重启 Live 即可，语言目录、路径或原生界面改变时再重新构建。

长期在本机开发，建议先在 [Xcode 的账户设置](https://developer.apple.com/documentation/xcode/sharing-your-teams-signing-certificates) 中为自己的团队创建 Apple Development 身份。若准备在 Mac App Store 以外分发，可采用 Developer ID Application。签名本身不包含独立打包或公证。两种身份的默认签名要求可能不同，请为同一安装持续使用同一团队和签名类型。

首次从临时签名迁移时，在新目录构建。把下方占位内容换成自己的完整签名身份名称或证书指纹。脚本使用指定的身份依次签名音频辅助程序和主应用。指定身份不可用时构建失败，不会退回临时签名。

```sh
export VOXORA_SIGN_IDENTITY='Apple Development: 你的完整签名身份'
native/build-macos.sh build-signed
open "build-signed/Voxora Live.app"
```

首次切换身份可能仍需重新授权一次。后续沿用上述身份和安装位置。若输出目录中已有 Voxora Live，脚本会先构建候选版本并检查完整性，再用旧版的[指定要求（Designated Requirement）](https://developer.apple.com/documentation/technotes/tn3127-inside-code-signing-requirements)分别校验主程序和辅助程序。校验失败将保留旧版，使用新的输出目录可独立试用候选版本。签名兼容不代表用户已授权，系统权限仍由 macOS 管理。

也可在替换已安装的应用前单独运行只读检查。参数顺序是已安装版本在前，候选版本在后。

```sh
native/check-update.sh "/Applications/Voxora Live.app" "build-signed/Voxora Live.app"
```

### 在窗口中选择和下载模型

首次打开点「模型设置」。已安装时，入口显示当前识别模型的名称。停止翻译后可以切换。

| 方案 | 首次下载合计 | 已有翻译模型时需另装 |
|---|---:|---:|
| Whisper Base · 轻量 | 1.50 GB | 148 MB |
| Whisper Small · 默认 | 1.83 GB | 486 MB |
| Whisper Medium · 优先识别准确度 | 2.88 GB | 1.53 GB |

三种方案共用 Hy-MT3 1.8B Q4_K_M。默认使用 Small。可在同一段音频上比较 Medium 和 Small 的识别效果与等待时间，出现积压时可切回 Small 或 Base。

面板显示本机缺少的文件大小。选择 Hugging Face 或 ModelScope，点击「下载并启用」。已安装时可直接「校验并启用」。完成 SHA-256 校验才切换，取消或下载失败时可重试。已完成的文件会复用，未完成的单个文件从头下载。损坏的文件不会被覆盖，需先移走报错文件。

默认保存在 `~/Library/Application Support/Voxora/models`。如已有 Core 的标准目录，可在构建前指定 `VOXORA_MODELS`，例如 `VOXORA_MODELS="$PWD/../voxora-core/models" native/build-macos.sh`。Live 和 Pot 指向同一目录时可以共享文件，各自记住模型。GUI 始终使用面板设置，终端还支持自定义路径。

模型面板分开标明音频输入、人声检测和翻译。Mac 上的 ScreenCaptureKit 采集所选应用的声音，Silero VAD 划定人声区间。这两步都无需另选下载档位。同语种只做转写，自动识别也会跳过同语种翻译。

### 字幕外观

停止采集，在「悬浮字幕」旁打开「外观」。预览与浮窗共用排版和绘制代码。点「应用」在本次打开的窗口中使用，点「保存为预设」会把这套设置保存在本机。点「恢复默认」后可预览出厂效果，再决定是否保存。

| 外观 | 适用场景 |
| --- | --- |
| 悬浮（默认） | 屏幕居中靠下，深色圆角背景随文字宽度调整，译文在上，原文在下 |
| 经典底栏 | 保留宽底栏，可改字号和背景强度 |
| 逐句气泡 | 默认从右下向上排列，新句入列，当前句的增量与更正原位更新 |
| 阅读栏 | 多条内容共用一块背景，方便对照上下文 |

四种外观均可选显示器、九宫格位置、垂直微调、字号、最大宽度、文字颜色、背景不透明度和停留时长。全屏时若与片内字幕重叠，可以保持底部居中，把「垂直微调」调到 +10% 试试。正值上移，负值下移，按可用屏高最多调整 25%，默认 0。双语顺序和外观独立。列表默认保留 4 条，支持 2–6 条。最新一句太长时会先缩小字号，必要时临时拓宽，下一句恢复原设置。定稿默认停留 8 秒，也可保持显示。浮窗鼠标穿透。

### 翻译术语表

在 Mac 窗口选定原声和目标语言，停止当前任务，点「术语表 → 选择 JSON 文件…」。选择 [AI 英译中示例](https://github.com/nikumatane/voxora-core/blob/main/examples/ai-en-zh.json) 或自己的本地词表。菜单可查看文件名、更换文件或取消使用。切换语言或退出应用会清除选择。保持相同语向时，实时字幕和本地文件共用这次选择。

```json
{
  "token": "词元",
  "access token": "访问令牌",
  "context window": "上下文窗口"
}
```

词表采用 UTF-8 JSON 对象，支持 1–64 对单行词条，每项最多 48 个字符。每次启动任务时读取文件，翻译时仅提示当前原文命中的最多 6 项，同一位置优先匹配较长的原词。分领域使用能减少多义词误译。模型可能采用其他表达，词表也无法恢复语音识别遗漏的词。无需开启「参考前文」。同语种转写不使用翻译词表。

命令行在实时和文件命令后添加 `--glossary terms.json`。Whisper 和 Qwen 两条识别路径都能将词表传给本地翻译模型。

### 实时字幕

1. 打开播放器或浏览器，从「音频来源」中选择一个正在运行的应用。列表按应用区分，同一浏览器里多个标签页的声音可能混在一起。
2. 选择原声和目标语言，例如英语转日语、日语转简体中文或简体中文转英语。原声支持自动识别，目标默认简体中文。两边选同一语种时，点击「开始转写」即可得到原文字幕。切换到不同语种后，可用「双语字幕」同时查看原文和译文。
3. 翻译时点击「开始翻译」。等底部出现「正在监听所选应用」再播放。首次使用时按 macOS 提示允许屏幕与系统音频录制。窗口使用 Whisper 的实验性 MPS 后端。
4. 停止后可换应用或语言，启停快捷键为 ⌘↩。预览保留最近 50 条，可选中文字复制或清空。下一次启动时重置预览。退出来源应用或关闭控制窗口会停止采集。

监听开始后，底栏显示的是采集会话状态。约 12 秒仍无首条字幕时，底栏会提示没有数据、静音、音量过低或已收到声音但尚无字幕。检测只使用所选应用送来的音频，声音可能来自音乐或环境声，不会自动改为全系统采音。

「参考前文」在 Mac 窗口中默认开启。翻译时可参考同语种的上一句原文，帮助理解省略和指代。英语当前句的前三个词如果在上一句中连续出现过，实时定稿会略过前文，减少相似句子串译。如果译文反复复述上一句，可先停止翻译，关闭「参考前文」后再开始逐句翻译。选定同语种转写时隐藏此开关。命令行默认逐句翻译，按需添加 `--context`。

**短暂停顿后补全上一条**。标准模式开启「参考前文」并使用悬浮或经典底栏时，Whisper 识别到英语原声后，会检查末尾是否为未完的短语。例如将 “We walked instead of…” 和 “driving home.” 一起交给当前翻译模型，在浮窗和预览中更新原来的一条。自动识别也支持。只保留相邻一条的原文，起音与上次尾音最多相隔 896 毫秒，合并后的原文跨度最多 12 秒。明确句号、问答、语言变化和已经合并过的字幕会阻止续接。误接或重读影响观看时，关闭「参考前文」即可停用。此功能不会重新训练模型，也无法保证恢复听错或漏掉的词。

「字幕响应」默认选「标准」。如果觉得字幕出现得慢，停止采集后切到「低延迟」再开始。低延迟会在较短的停顿处提前送出音频，常规安装沿用所选 Whisper 模型。短暂停顿也可能在句中出现，发现拆句影响理解时可切回「标准」。这个选项只影响实时字幕。

**可选的 Qwen3-ASR 试用**。已安装试用依赖和本地权重时，构建前设置 `VOXORA_TRIAL_QWEN` 指向模型目录。依赖装在其他环境时，可用 `VOXORA_TRIAL_SITE` 指定对应的 site-packages 目录。构建脚本只写入路径。普通安装的下载列表仍只提供上方三个 Whisper 方案。配置试用后，模型面板可关闭本次启动的 Qwen 优先选项。仅在指定应用、低延迟、明确原声语言时使用 Qwen。自动识别、标准模式、文件模式均使用所选 Whisper。详见[试用配置](tools/foreground.md)。

英语 Qwen 试用会按发言长度和停顿强度决定端点。短答遇到明确静音可在 352 毫秒后结束，2–3 秒的发言留出 224–256 毫秒，3 秒以上优先利用停顿，减少 5 秒上限切进下一个单词的机会。第一次动态草稿确认在累计 1088 毫秒人声时尝试，未取得一致结果时可能更晚。静音期间可提前识别，重新开口会使旧结果失效。

同时开启「参考前文」和「悬浮字幕」时，英语试用会检查部分未完成的短语和数词。前后人声相隔不超过 512 毫秒时，最多把两个相邻窗口一起重听、重译一次，更新原来的字幕和预览。快速换人时存在误接可能，关掉「参考前文」即可停用此项。自动断句只识别人声停顿，不能保证分清说话人。关闭「悬浮字幕」后只在控制窗口显示。「低音量模式」使用阈值 45，背景噪声较大时可关掉，恢复阈值 180。

打开窗口时不启动采集。实时模式不保存音频或字幕文件。

可从菜单「Voxora Live → 检查录屏与系统录音权限…」预检主应用权限，未开启时由 macOS 请求。首次启动也可以用 `open "build/Voxora Live.app" --args --request-capture-access` 显式请求。这个检查不会启动录制，不需要麦克风。若尚未确认授权，请按 [Apple 的说明](https://support.apple.com/zh-cn/guide/mac-help/mchld6aa7d23/mac)在「系统设置 → 隐私与安全性 → 录屏与系统录音」中允许 Voxora Live，按提示重新打开。临时签名的本地版本更新后可能需要重新授权。实际能否采集，以启动所选应用的字幕后显示「正在监听所选应用」并收到声音为准。

### 本地文件

选择「本地文件」并打开视频或音频，也可在空闲时直接拖入单个本地文件。该模式读取第一条音轨，不要求播放、录屏或麦克风权限。实时与文件模式共用模型和语言选择，同一时间只运行一个任务。

1. 选定原声、目标语言及是否输出双语。默认启用「智能断句」，合并紧邻且语义未完结的片段。选同一语言时保留原始转写。文件的「参考前文」单独设置，默认关闭。
2. 点击「生成字幕」。进度按完成的音频窗口更新，短片可能只更新一次。预览保留最近 50 条，完整字幕暂存在本机。运行中可以「取消生成」。
3. 完成后点「导出 SRT」并选择新文件名，已有文件不会被覆盖。预览标题显示生成时的字幕文件名，悬停可查看源文件路径。切换输入后可「导出上次结果」。下一次成功生成会替换上一次结果，退出会清除临时字幕。若尚未导出，窗口会在替换或退出前提醒。

在终端中也可直接写入 UTF-8 SRT。请同时更新 Core 和 Live。命令行默认逐条翻译，按需添加 `--smart`、`--context`、`--bilingual`。Apple Silicon 可添加 `--asr-device mps`。

```sh
voxora-live file movie.mp4 --source en --target zh --smart --bilingual -o movie.zh.srt
```

文件子命令向标准输出发送 JSON Lines。首个 `start` 事件报告 `duration_ms`（未知为 `null`），`cue` 包含 `start_ms`、`end_ms`、`source_text`、`target_text`，`progress` 报告 `processed_ms`。成功时收到 `done` 和总条数 `count`，进程退出码为 0。静音或处理失败时错误发往标准错误，正常取消或失败会清理本次未完成的字幕。

## 终端管道

用 `voxora-live languages` 查看可选语种及代码。以 `--source en --target ja` 将英语译为日语，以 `--source en --target en` 生成英语原文字幕。自动识别出与目标相同的语言时，Core 也会跳过该条翻译。原文和译文相同时，浮窗和预览只显示一份文字，`--bilingual` 的 JSON 仍保留两个字段。

可执行 `voxora-live models list` 查看本地状态。命令行示例如下，安装和选择是分开的操作。只有 install 联网。

```sh
voxora-live models install --profile small --host modelscope
voxora-live models select --profile small
```

终端推理依次使用显式 `--asr` 和 `--mt`、对应的 `VOXORA_ASR` 和 `VOXORA_MT` 环境变量、Live 保存的选择。自定义目录请在终端也设置 `VOXORA_MODELS`。

若已安装 FFmpeg，可将视频按原速送入 Live。此命令只解码媒体文件，不会打开录屏权限。输入约定为 **16 kHz、单声道、有符号 16 位小端 PCM**，不要传入带头部的 WAV 文件。Windows 请用 cmd.exe 或 PowerShell 7.4 及以上版本运行二进制管道。

```sh
ffmpeg -nostdin -loglevel error -re -i movie.mkv -vn -ac 1 -ar 16000 -f s16le - | voxora-live --stdin --source auto --target zh --bilingual
```

终端的标准输出为 UTF-8 JSON Lines，时间单位为毫秒。开启 `--bilingual` 才包含原文。下列数据仅展示格式。

```json
{"start_ms": 3400, "end_ms": 4260, "target_text": "早上好。", "source_text": "Good morning."}
```

需要在播放前生成完整字幕时，直接交给 Core 更合适。这样能保留文件时间轴，也不用按实时速率读取。

```sh
voxora-core translate movie.mkv --output movie.zh.srt --bilingual
```

## macOS 采集与悬浮字幕

确保已安装 Xcode 命令行工具。在本仓库根目录编译一次 Swift 辅助程序。使用其他放置位置时可把 `VOXORA_MAC` 设为可执行文件的完整路径。

```sh
mkdir -p build
swiftc -O -target "$(uname -m)-apple-macosx13.0" -parse-as-library native/CaptionAppearance.swift native/SubtitlePanel.swift native/VoxoraMac.swift -o build/voxora-mac
export VOXORA_MAC="$PWD/build/voxora-mac"
```

优先选择要听的应用，以免把其他应用的会议、音乐或通知混入字幕。应用必须已启动。下面的命令只选中 Safari，传入的标识符找不到时会报错退出。

```sh
voxora-live --app com.apple.Safari --target zh --overlay --bilingual
```

若需要处理所有应用混合后的声音，可显式使用以下命令。

```sh
voxora-live --system --target zh --overlay
```

- 首次使用 ScreenCaptureKit 时，macOS 可能要求授予屏幕与系统音频录制权限。辅助程序只订阅系统音频输出，不读取麦克风或保存视频帧。受保护媒体可能无声。
- 命令行启动的浮窗默认位于主屏幕中央靠下，鼠标可穿透。纯文本双语按原文、译文的顺序合并一批，定稿后 8 秒隐藏。按 Ctrl+C 结束。Mac 控制窗口可选择上文的四种外观。
- 原始音频仅在内存中处理。终端会显示字幕，使用重定向保存输出时请留意字幕内容的隐私。

采集启动后终端会提示 `capture ready`。在 Apple Silicon 上，可为上述命令添加 `--asr-device mps` 启用实验性 Metal 加速。需要参考同语种上一句时加 `--context`，使用这些选项前请同步更新 Core。

## 查看实时耗时

同步更新 Core 和 Live 后，实时模式默认在本机计时。新版 Mac 窗口的字幕预览旁有「耗时」按钮，收到第一批字幕后会显示毫秒数。点开可查看最近一批的分项、累计丢段和最近 100 批有字幕记录的 P50、P95。分位数在排序后的相邻值之间线性插值。停止后仍可查看，清空预览或开始下一次实时采集时重置。窗口只在内存里保留统计，不上传音频、文字或指标。

终端的字幕 JSON 仍走标准输出。带有 `voxora-metrics: ` 前缀的单行 JSON 走标准错误，无字幕正文、音频和应用名称。需要自己保存数值时，在 macOS 的 zsh 或 bash 里使用下方命令。它只收集指标，其他诊断仍会显示。实时命令和回放命令都支持 `--no-metrics`。文件转 SRT 的进度协议保持不变。

```sh
voxora-live --app com.apple.Safari --source ja --target zh --overlay --asr-device mps \
  2> >(awk '/^voxora-metrics: / {sub(/^voxora-metrics: /,""); print; next} {print > "/dev/stderr"}' > timings.jsonl)
```

| 事件 | 字段 | 计时口径 |
| --- | --- | --- |
| startup、splitter | `model_load_ms`、`vad_load_ms` | 创建推理管线和初始化分段器，单列，首次推理仍可能有额外开销 |
| capture | `capture_ms`、`pcm_ms` | ScreenCaptureKit 每块音频末尾到回调，以及转换 PCM 并写入管道的平均耗时。首块单报，后续约每秒汇总一次。时钟不可信时采集延迟为空 |
| batch | `vad_ms`、`wait_ms` | 前者累计本段逐帧检测的计算，包含收音期间的工作。后者从收到最后一个人声帧到分段就绪，包含尾部静音。两者有重叠 |
| batch | `queue_ms`、`prep_ms` | 分段就绪到开始处理，以及音量调整和样本转换 |
| batch | `asr_setup_ms`、`asr_decode_ms` | Whisper 同步调用（含自动语言检测等）及随后迭代结果时的计算。后者可能含音频编码、解码、词对齐，不含翻译和调用方等待 |
| batch | `mt_ms`、`mt_calls` | 本批所有翻译的累计耗时和次数，纯转写时均为零 |
| batch | `output_ms`、`other_ms` | 格式化、刷新字幕与写浮窗管道的耗时，以及剩余的分段处理等开销 |
| batch | `first_ms`、`total_ms` | 从收到最后一帧人声，到发出第一条字幕、发完整批字幕。无字幕或没有可靠的人声帧时间时为空 |
| batch | `index`、`cues`、`dropped` | 已处理批次序号、字幕条数、截至本批完成时的累计丢段数 |
| batch · 浮窗 | `onset_to_first_ms` | 按人声起点估算首次浮窗输出，可能是草稿。若 `joined` 为真，则是本次续讲到首次更新的时间 |
| batch · 浮窗 | `draft_updates`、`longest_draft_gap_ms` | 本批实际显示的草稿次数，以及首次草稿到定稿写出之间相邻更新的最长间隔。未输出草稿时为 0 次和 null。相同文字也按写出计，不包含屏幕刷新 |
| batch · 浮窗 | `early_draft`、`streamed_updates` | 是否实际写出早期草稿，以及定稿翻译过程中提前写出的次数。两者均计入草稿统计，未额外保存字幕内容 |
| batch · 浮窗 | `guard_asr_ms`、`guard_reused` | 停顿期间预识别的耗时和是否复用。已计入累计识别，可能与等待断句、排队重叠，请勿重复加到总延迟 |
| batch · 浮窗 | `cumulative_asr_ms`、`draft_mt_ms` | 累计识别（含试识别）和草稿翻译。提前完成的工作与收音重叠，复用时最终批次的解码时间可以为零 |
| signal | `state` | 未出首条字幕时的应用音频状态变化，包含 `no_pcm`、`silent`、`quiet`、`audio` 和 `listening` |
| overlay | `index`、`received_ns`、`submitted_ns` | 按 `batch.overlay_index` 关联，后两个时间戳之差为浮窗读取到 AppKit 提交的时间。实际屏幕刷新另有延迟 |

`total_ms` 约等于等待断句、排队、预处理、识别准备、识别迭代、翻译、输出和其他耗时之和。它不含系统采集和屏幕绘制。每段独立计算总耗时后再求分位数，不能把各阶段的 P50 相加。强制切段时，最后一帧人声可能落在一句话中间。静音、配乐、连续对白也会影响 VAD 边界。对未按原速输入的 `--stdin`，这些数值只能反映处理过程，不能估计观看延迟。RMS 模式没有逐帧到达时间，仍会报告模型分项。

macOS 实时采集使用同机单调时钟，单位为纳秒。供离线核对时，`capture.end_ms` 对应累计送出的音频长度，`end_ns` 对应这块音频末尾的系统时间。若音频时间戳连续，可用最近一次有效采样估算 `batch.voice_end_ms` 对应的系统时间，再与 `batch.voice_ns`（人声帧读入）、`overlay_write_ns`（开始写浮窗）、`overlay.submitted_ns` 对照。按序号关联事件，不依赖进程间日志的先后顺序。

## 比较 Mac 识别后端和预识别

[四语流式字幕实验](tools/stream_live.md) 支持用本地 WAV 原速复测，或从实时 PCM 管道读取。可单独选择增量译文、长句草稿、自适应停顿和单轮搜索。[稳定前缀、后台校正和原生流式识别](tools/review.md) 提供独立实验命令和 M5 四语对照。[前台识别对照](tools/foreground.md) 包括 Qwen3-ASR、动态草稿、Apple 中文自主断句和单次桌面试用。普通启动保持原有配置。

[技术演讲字幕评测](tools/technical_speech.md) 用英语和日语原声检查数字、术语和语义完整性，列出了原生分块、双语草稿确认和后台词表校正的计算成本。附本地日志汇总命令。

[本地基准与复测方法](tools/benchmark_live.md) 提供 faster-whisper、MLX Whisper 和 WhisperKit 的日语 WAV 对照。可单独测识别、峰值 RSS 和字符错误率，也可按原速比较等待断句期间的预识别。实验与桌面设置分开，正常使用无需安装额外后端。

## 不录音也能复测延迟

提供一段 16 kHz 单声道 PCM16 WAV，程序按原速向 Live 的分段、队列和推理模块送入样本。不会播放声音或申请录制权限。默认使用 Live 选中的模型。对照时保持音量、语言和模型相同。

```sh
python -m voxora_live.replay sample.wav --asr-device mps --source ja --context --threshold 45 --vad rms
python -m voxora_live.replay sample.wav --asr-device mps --source ja --context --threshold 45 --overlap-ms 0
python -m voxora_live.replay sample.wav --asr-device mps --source ja --context --threshold 45
python -m voxora_live.replay sample.wav --asr-device mps --source ja --context --threshold 45 --low-latency
```

标准输出为每段的 JSON 数据，不包含语音文本。标准错误汇总有字幕的片段数、延迟中位数和最大值。模型装载结束后开始计时。默认在每行中附带上述 batch 字段，首条与整批统计到模型返回结果为止，回放没有浮窗，输出耗时为零。回放的 `delay_ms` 用 WAV 的播放时钟计算，包含读入调度偏差，可能与 `total_ms` 略有不同。

- `voice_end_ms` 记录 Silero 检测到的最后一帧人声结束时间，旧版 RMS 模式用最后超过音量门限的帧。两者估算的句尾可能不同。比较观看延迟时应独立标注相同发言的句尾，并匹配对应的字幕。
- `reason` 为停顿（pause）、到达时长上限（len）、输入结束（eof）或旧版分段（rms）。`overlap_ms` 为与上一段实际共享的音频长度。
- `compute_ms` 为整段的模型处理时间。`delay_ms` 从最后一个有声帧到该段全部字幕生成完成，计入静音等待和排队，不包含系统采集或屏幕绘制时间。
- `cues` 为该段生成的字幕条数。没有输出的片段延迟为 null。队列积压丢段会单独警告，需一起检查。

## 延迟与边界

Mac 控制窗口、终端和回放工具默认启用流式 Silero VAD。请同时更新 Core 和 Live。检测器在 CPU 上使用 faster-whisper 自带的模型，无需额外下载。每 32 毫秒检测一次人声，保留最多 320 毫秒的开头音频。标准模式下，独立短句等待约 640 毫秒停顿，较长的句子缩短到 256 或 160 毫秒。默认连续讲话约 5 秒会强制切分。

Mac 标准响应使用悬浮或经典底栏时，有以下处理。

- 自动识别或指定英语、目标为简体中文时，累计约 1.31 秒人声后先做一次限长识别。只在识别为英语、有至少四个词且通过残词与数字检查时提前显示。跨段续讲沿用原来的等待策略。自动识别时，即使没有提前写出，也可能增加一次推理。
- 没有早期字幕时，仍在约 2.1 秒尝试普通草稿，约 3.6 秒可再试一次。若早期字幕截去了未完成的尾部，在普通草稿时机复查一次，原文和译文均保留已显示开头时才更新。
- 持续英语长句有早期字幕且未触发停顿预识别时，在约 2.94 秒和 4.86 秒各有一次补写机会。第一次要求原文前缀不变，且后文以明确的连接词开始。第二次仅在第一次已补写且新增至少三个词时考虑修订后半句。首句保留，最终译文可以整句修正。普通草稿中包含 and 连接的后半句且中文有对应逗号时，仍可在约 4.1 秒单独补写一次。
- 部分英译中长句的定稿翻译使用 Core 的流式回调。仅在已显示草稿的开头保持一致、中文逗号或分号处新增至少五个字符、末尾不是数字时提前写出，间隔至少 120 毫秒。跨段回改和多条合并展示的结果等待定稿，避免覆盖上一条。草稿不写入翻译上下文或预览记录。
- 草稿使用限长解码，普通草稿独立翻译，保留术语提示。检测到续讲时可带上上一条未完成的原文，沿用原来的浮窗编号。预览窗口只接收定稿，续讲时通过 `replace_previous` 和相同的 `start_ms` 更新上一行。额外试识别会增加计算量，队列积压时优先保留定稿。
- 持续说话 2 至 4.5 秒时，首次出现 64 毫秒的短暂停顿就可以开始预识别。仅在语音起点所在窗口和最后一帧人声都没变、正常停顿且没有重叠时复用结果。恢复讲话后会用完整音频重新识别。预识别与收音并行，会增加模型负载。
- 讲话超过 3 秒后，结合人声概率调整断句。明显停顿时等待 160 毫秒，超过 4.5 秒后缩短到 96 毫秒。仍有较强语音信号时多等 64 毫秒。长句上限为 7.68 秒，超过原上限的窗口会在翻译前合并相邻且未说完的识别片段。
- 强制切分后的重叠续段先按时间戳去重，开启上述修正时也会在翻译前合并相连的识别片段。列表布局、无浮窗、低延迟、文件和标准输入各自保留原有的分段方式。透明浮窗维持设置的最大宽度，圆角底色跟随文字变化。超长双语字幕在最小字号下仍放不下时，保留临时加宽保护。

强制切分后，紧接着的下一段会带上前一段末尾最多 960 毫秒的音频。Core 在翻译前用原文和词级时间戳去掉已覆盖的重复开头。长停顿后不再复用。发音相近、识别结果变化和翻译补全仍会造成错词或重复。

- `--low-latency` 仅搭配 Silero 使用。独立短句的停顿阈值缩短到 448 毫秒，达到 2 秒的发言缩短到 96 毫秒。强制切段后的短续句仍等 256 毫秒。没有停顿时仍可能等到约 5 秒才提交。
- `--overlap-ms 0` 仅启用 Silero，关闭重叠和去重。可调范围为 0–1500 毫秒。
- `--vad rms` 恢复按音量分段，使用 20 毫秒帧和 400 毫秒静音，关闭跨段重叠。持续配乐可能使其频繁达到 5 秒上限。
- `--threshold` 默认 180。Silero 模式仅用它检查人声起点。音量小导致漏句时可尝试 `--threshold 45`。低电平片段在识别前最多放大 12 倍。

- `--stdin` 按顺序处理所有片段。推理赶不上输入速度时，管道会等待。
- `--app` 和 `--system` 采集和断句独立于推理。一个消费者顺序完成识别、翻译和字幕写出，保留上下文和回改顺序。最多保留两个待处理片段。新片段到来且队列已满时丢弃最早的待处理片段，向标准错误报告其时间，并保留后续片段原始时间戳。

## 开发验证

```sh
PYTHONPATH=../voxora-core/src:src python3.12 -m unittest discover -s tests -v
```

在 Mac 上还可用模拟引擎验证窗口的字幕收发、错误提示、停止和关闭，不需要模型或录制权限。

```sh
mkdir -p build
swiftc -parse-as-library native/CaptionLanguages.swift native/tests/CaptionLanguagesTests.swift -o build/test-languages
build/test-languages
swiftc -parse-as-library native/CaptionAppearance.swift native/tests/CaptionAppearanceTests.swift -o build/test-appearance
build/test-appearance
swiftc -parse-as-library native/CaptionAppearance.swift native/SubtitlePanel.swift native/tests/SubtitlePanelTests.swift -o build/test-panel
build/test-panel
swiftc -parse-as-library native/CaptionAppearance.swift native/ModelStore.swift native/FileJob.swift native/LiveSession.swift native/tests/LiveSessionTests.swift -o build/test-session
build/test-session
swiftc -parse-as-library native/CaptionAppearance.swift native/ModelStore.swift native/FileJob.swift native/LiveSession.swift native/tests/FileJobTests.swift -o build/test-file
build/test-file
swiftc -parse-as-library native/ModelStore.swift native/tests/ModelStoreTests.swift -o build/test-model-store
build/test-model-store
swiftc -parse-as-library -DVOXORA_TIMING_TESTS native/CaptionAppearance.swift native/SubtitlePanel.swift native/VoxoraMac.swift native/tests/CaptureTimingTests.swift -o build/test-capture-timing
build/test-capture-timing
native/tests/BuildSigningTests.sh
```

签名回归测试需要可执行的 `voxora-live`，使用临时目录和临时签名，验证兼容更新及拒绝不兼容更新时保留原应用。不会启动采集、申请隐私权限或使用个人签名身份。

单测覆盖人声门限、停顿、强制切分、尾音重叠、异常输入、实时积压和双语输出。已在 Apple Silicon 上用独立测试应用验证指定应用采集、英日混合转中文、浮窗更新及自动隐藏。在原生 macOS 全屏 AVPlayer 测试中，窗口层级检查确认字幕覆盖视频。其他播放器、浏览器全屏和长期运行仍需更多验证。
