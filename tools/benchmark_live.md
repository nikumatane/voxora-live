# Mac 端识别与提前断句实验

这个工具在本地对照同一段日语录音。它使用 Live 的 Silero 分段和 Core 的识别、去重与翻译逻辑。桌面程序的模型选择、授权和断句设置保持原样。请将 Core 和 Live 一起更新。

## 复测

在 Live 仓库根目录运行，使用 16 kHz 单声道 PCM16 WAV 和本地模型目录。参考稿为纯文本日文原稿，省略 `--reference` 时不计算字符错误率。默认打印 JSON Lines 数值和模型目录名。加 `--include-text` 后输出包含原文和各条字幕，请留意保存位置。

```sh
ASR=/path/to/whisper-medium
MT=/path/to/Hy-MT3-1.8B-Q4_K_M.gguf

# 单独识别。每组独立启动，先预热第一个窗口，再重复同一输入。
python tools/benchmark_live.py ja.wav --asr "$ASR" --reference ja.txt --repeat 3

# 按音频原速实际送帧，开启日译中。只改变预识别策略。
for policy in off guard broad; do
  python tools/benchmark_live.py ja.wav --asr "$ASR" --mt "$MT" \
    --reference ja.txt --paced --preview "$policy" --overlap-ms 320
done
```

- 默认使用本地 faster-whisper 和 MPS。用 `--search greedy` 测温度 0 的单路径解码，`--search adaptive` 只在重叠窗口保留宽度 3，其余用单路径。默认 `standard` 保留当前 Core 的搜索设置。
- MLX 请单独建测试环境，安装 Core、Live 及 `mlx-whisper==0.4.3`。本次使用 Python 3.12、MLX 0.33.0、NumPy 2.5.5、Numba 0.68.1。用 `--backend mlx --asr /path/to/whisper-medium-mlx`，本地目录内需有 config.json 和 weights.npz 或 weights.safetensors。只使用单路径解码。首次导入、模型编译、首次词对齐可能偏慢。
- WhisperKit 使用 [本地 Swift 工具](whisperkit/README.md)。Python 会在临时目录写入单个 WAV 窗口并在结束时清理。识别时间含本地桥接，另给出 `native_ms`。主进程与辅助进程峰值分开记录，不能推断系统服务和整机内存占用。
- 固定日语、低延迟断句、音量门限 45、默认重叠 960 ms。传入本地 GGUF 时启用前文，翻译为中文。省略 GGUF 时只转写。每轮清空对话历史，同一进程复用模型。
- `off` 等待原断句。实验策略 `guard` 仅在没有跨段重叠且已经停顿 160 ms 时试算。短于该时长的停顿窗口会直接完成。对照策略 `broad` 在 64 ms 试算，也包括重叠窗口。只有同一起点、同一末帧、由停顿确认且有结果的候选才会提交，恢复说话、强制切段和输入结束均按完整窗口处理。未确认的结果不翻译，不改变对话历史。
- 预识别只支持原速回放。基准工具不会丢掉应计分的正式窗口。若模型处理过慢导致队列溢出，当次报错终止。桌面端另有实时积压丢段策略。
- `asr_ms` 包括样本预处理、识别和去重。复用的候选在正式窗口中只计一次，未使用候选的累计计算另见 `wasted_asr_ms`。`delay_ms` 从 VAD 末帧的音频时刻算到整批完成，包含等待，不含系统采集、悬浮窗和实际屏幕刷新。没有字幕时为空。逐批对齐后再算改善幅度。
- CER 在整段原文上做 NFKC 规范化，仅保留字母和数字，包含假名和汉字。CER 计入附和、改口、同音异写和重复。需同时核对原文关键信息、数字、语义及译文。漏掉的对白不能作为提前出字。

## M5 小样本基准

Apple M5、24 GB，28.5 秒日语访谈加 1.5 秒静音，8 批，带背景配乐。使用同一组低延迟窗口，重叠 960 ms，首段预热后每组 3 轮。识别 P50 为 24 个窗口的中位数，WhisperKit 取原生运行时间。固定多语 FP16，输入稿取 [mic-J F03](https://nihongo.hum.tmu.ac.jp/mic-j/mic-j_corpus_ji/F03.html) 第 10–23 行，规范化后 143 字。下表不含翻译。模型与素材由测试者在本地准备。

| 后端 | 模型 | 识别 P50 / P95 (ms) | 峰值 RSS (MiB) | CER |
|---|---|---:|---:|---:|
| faster-whisper | Small | 203 / 288 | 930 | 28.67% |
| MLX Whisper | Small | 121 / 151 | 911 | 28.67% |
| WhisperKit | Small | 164 / 263 | 139 | 35.66% |
| faster-whisper | Medium | 584 / 895 | 2163 | 30.07% |
| MLX Whisper | Medium | 334 / 533 | 1984 | 28.67% |
| WhisperKit | Medium | 751 / 1244 | 219 | 28.67% |
| MLX Whisper | Large v3 Turbo | 338 / 587 | 1826 | 27.27% |

WhisperKit 统计 Swift 进程，不含外部 Core ML 服务。首次加载和缓存命中的耗时差异较大。faster-whisper 默认搜索宽度为 3，改为单路径后 Small、Medium 分别为 165、430 ms，但两者都漏了一个追问。后端与搜索策略共同影响速度。

在同一视频另做原速回放，使用 Hy-MT3 1.8B Q4_K_M 日译中。选择 320 ms 重叠仅在本片段的强制切段处消除了重复并找回追问。以下两档仍是实验候选，不会自动修改 Live 的选择。

| 候选 | 识别 | 不提前 P50 | 保守预识别 P50 / P95 | 峰值 RSS 含翻译 | CER |
|---|---|---:|---:|---:|---:|
| Fast | MLX Medium | 774 ms | 624 / 1110 ms | 3562 MiB | 27.97% |
| Quality | faster-whisper Medium | 900 ms | 798 / 1083 ms | 3709 MiB | 27.27% |

相同 320 ms 重叠与保守预识别条件下，WhisperKit Medium 的 P50 为 1014 ms，P95 为 1481 ms，CER 为 27.97%。

Fast 与 Quality 都只复用了 2 批候选。按相同批次配对，短句分别省约 267–293 ms 和 263–282 ms。全部 8 批的平均节省约 97 ms 和 65 ms，包含运行波动。其他批次收益有限，不能把两组 P50 的差当成每句的收益。两档只差 1 个字符编辑，其他语种、长视频和不同噪声环境还需要独立验证。
