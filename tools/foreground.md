# Mac 前台识别对照

本轮用相同原声、目标语言、翻译模型和动态试译策略比较 Qwen3-ASR 与 Whisper。另在中文样本上测试 Apple SpeechTranscriber。桌面低延迟试用单独启用，普通启动和文件翻译沿用所选 Whisper。

## 复测

准备 [Live 的本地推理环境](stream_live.md) 和同步更新的 Core。Qwen 额外使用 `mlx-qwen3-asr==0.4.4`，本地 Qwen3-ASR 0.6B 的 BF16 权重按 FP16 加载。Whisper Fast 用 `mlx-whisper==0.4.3` 和 MLX 格式的 Medium。Quality 用 faster-whisper Medium、MPS、beam 3、单轮搜索。模型只在本地加载，未安装相关依赖时普通模式仍可用。

每次只跑一个组合。使用 16 kHz 单声道 PCM16 WAV，输入按媒体时钟送帧。正式测试前预热第一窗，重置历史和 VAD。可用 `--metrics-only` 关闭字幕输出。显式增加 `--include-source` 才会在窗口计时记录中附带原文，注意保存位置。没有启用后台重译。

```sh
MT=/path/to/Hy-MT3-1.8B-Q4_K_M.gguf
QWEN=/path/to/Qwen3-ASR-0.6B
for mode in fast quality; do
  python tools/stream_live.py --wav ja.wav --source ja --target zh \
    --engine qwen --asr "$QWEN" --profile "$mode" --mt "$MT" --adaptive --dynamic
done

python tools/stream_live.py --wav ja.wav --source ja --target zh \
  --engine whisper --asr /path/to/whisper-medium-mlx --profile fast \
  --mt "$MT" --adaptive --dynamic
python tools/stream_live.py --wav ja.wav --source ja --target zh \
  --engine whisper --asr /path/to/whisper-medium --profile quality --beam-once \
  --mt "$MT" --adaptive --dynamic
```

- Fast 的最大连续发声窗口为 4992 毫秒。使用 Qwen 或动态草稿时，Quality 上限为 6400 毫秒，短停顿至少等 352 毫秒，语音跨度达到 2.5 秒后至少等 224 毫秒。两档 Qwen 使用同一识别器。Whisper 在强制切分时使用 320 毫秒重叠和词级去重。Qwen 不提供这里所需的词级对齐，使用不重叠的音频。
- 双次试译在同一个窗口累计 24 和 40 个有声帧时触发，即 768 和 1280 毫秒。两份译文开头一致时先显示共同部分。若原声识别开头稳定、语序改变，可展示较短的暂定开头。如果还没有草稿，长句在累计 66 个有声帧时再尝试一次。超过 3.5 秒不再试译。采集队列繁忙时优先处理正式语音。试译不写翻译历史。
- `draft` 是未确认的内容，`partial` 是已确认语音的增量译文，`final` 为整窗完成。首次出字取第一条已发布的非空译文。去除标点、空格并统一大小写后，最后一次草稿无法作为正式字幕的开头算改写。撤销草稿用 `clear`。
- 草稿可能改写主语、否定和数字，不能当成定稿。如果队列积压导致整个窗口被丢弃，程序会清除它的草稿并重新计时。

## Apple 中文自主断句

使用 macOS 26 或更高版本及已安装的中文语音资源。Swift 程序原速输入，每个音频帧 32 毫秒。Fast 在有 4 个有效字符时试译，Quality 等下一个独立音频批次仍确认至少 4 个字符。句末标点、足够长的逗号分句、长度上限和系统定稿都可以触发提交。短语被系统改写时重新对齐已提交文本的末端，已提交的字幕不会事后回写。一次更新中的多条字幕可能共享粗略时间范围。

```sh
mkdir -p build
swiftc -target arm64-apple-macos26.0 -parse-as-library tools/benchmark_apple.swift -o build/benchmark-apple

# 仅输出中文识别分句，内容留在本地管道
build/benchmark-apple zh_CN zh.wav --include-text | python tools/segment_apple.py --profile fast

# 从同一个本地文件开始，包含真实的字幕翻译和计时
python tools/segment_apple.py --reader build/benchmark-apple --wav zh.wav \
  --mt "$MT" --target en --profile quality --metrics-only
```

这里的句首和句末由系统识别批次估计。一次标点更新可以明显晚于实际发声，时间精度与 Silero 不同。比较引擎时应同时核对同一个参考句尾的完成延迟。Apple 的辅助服务在客户端进程树之外。

## 单次桌面试用

可向原有 Mac 应用单次启动环境传入 `VOXORA_TRIAL_QWEN`，值为 Qwen 模型绝对路径。若 MLX 位于另一个兼容的本地 Python 环境，`VOXORA_TRIAL_SITE` 可指定其可信 site-packages 绝对路径，只有试用子进程会加载。不会重签应用、替换默认模型或写入系统环境。正常退出后重新打开即可回到普通配置。

在实时面板选择一个应用，明确选择中文、日语、英语或韩语原声，选择「低延迟」。开启「悬浮字幕」可以看见带 ≈ 标记的试译，预览历史只保存整窗字幕。关闭悬浮字幕会略过不可见的草稿计算。「标准」、原声「自动」、显式 Whisper 路径和离线文件仍走原引擎。原生模型列表继续显示原来的选择。该入口使用 Qwen Fast，Quality 与 Apple 实验在命令行复测。

默认阶段日志保留原协议。桌面分项对应正式窗口的实际处理时间，复用预识别时本次解码可以接近零。查看结构化日志中的 `cumulative_asr_ms`、`draft_mt_ms` 可了解所有前置试算。日志不包含字幕内容。

## Apple M5 24 GB 四段对白实测

沿用[上一轮语料](stream_live.md)，一共约 298.5 秒。中文译英，日英韩译中。每段每档各原速跑一次，未录取系统音频或窗口绘制时间。时间单位毫秒，依次为中位数 / P95。首字从语音窗口开口起算，整窗从最后有声帧起算。句尾是参考话轮结束到包含末词的窗口译文完成，按整段识别编辑距离对齐，至少匹配一半且命中末尾，再核对时间范围。日语和韩语参考时间为近似值。

| 前台和档位 | 首字 | 整窗 | 参考句尾 | 句尾命中 | 草稿覆盖 | 改写 / 草稿 | 峰值 RSS | 物理占用峰值 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Qwen3-ASR Fast | 1485 / 2490 | 517 / 653 | 630 / 2945 | 65/75 | 54/100 | 19/54 | 3.14 GiB | 3.49 GiB |
| Whisper Medium Fast | 1684 / 2748 | 597 / 960 | 804 / 4120 | 59/75 | 52/100 | 20/52 | 3.57 GiB | 3.35 GiB |
| Qwen3-ASR Quality | 1488 / 2728 | 539 / 767 | 676 / 3283 | 63/75 | 48/93 | 16/48 | 3.14 GiB | 3.49 GiB |
| Whisper Medium Quality | 1863 / 3088 | 862 / 1528 | 1165 / 4493 | 64/75 | 49/93 | 26/49 | 3.64 GiB | 2.65 GiB |

窗口粒度和模型漏识会影响统计。仅取同一档位两者都对齐的参考句尾，Fast 共 58/75 个，Qwen 为 639 / 3314 毫秒，Whisper 为 800 / 3448 毫秒。Quality 共 61/75 个，Qwen 为 657 / 3283 毫秒，Whisper 为 1159 / 3840 毫秒。

峰值按 100 毫秒间隔同时采样测试客户端及其直接子进程的 RSS 和 macOS physical footprint，分别取峰值。共享页可能重复计算。内存口径不能相加。

### 正确性

识别数值为英文词错误率及中日韩字符错误率。括号内为译文命中的预选事实数，每段共 8 项。隐藏模型与模式后打乱译文，由 AI 按同一事实清单检查。样本少，不适用于估计通用准确率。

| 原声 | Qwen Fast | Whisper Fast | Qwen Quality | Whisper Quality |
|---|---:|---:|---:|---:|
| 中文 | 21.32%（4/8） | 40.44%（1/8） | 21.32%（5/8） | 30.88%（3/8） |
| 日语 | 30.51%（3/8） | 34.24%（3/8） | 30.51%（4/8） | 32.88%（3/8） |
| 英语 | 23.94%（7/8） | 28.64%（7/8） | 23.94%（7/8） | 28.17%（7/8） |
| 韩语 | 3.28%（6/8） | 4.01%（6/8） | 3.28%（6/8） | 3.65%（5/8） |

识别错误率无法充分反映分段后的含义。日语录音中的月份被拆在「十」和「一月」之间，中文译文可能丢失十位。两档前台都可能发生这个问题。Qwen Quality 英译中有两窗出现了上下文提示词。表中保留原始跑分，Core 修正后用相同识别结果和上文单独验证了两窗的增量与正式译文。

### 前缀对照

仅用上一轮 12 个方向的相同识别及译文做离线分析。两种策略都用当前英文缩写处理规则。固定 896 和 1600 毫秒两次试算，不增加第三次，不重测时。Fast 的严格确认显示 73/300 条，改写 17 条。启用原文开头一致时的短草稿后显示 113 条，改写 35 条。Quality 从 73 条、改写 18 条到 105 条、改写 35 条。更早的提示与稳定性有取舍，正式历史仍仅保存整窗结果。

### Apple 中文与本地翻译

- Fast 字符错误率 19.85%，按分句范围估算首字 1199 / 3031 毫秒。27 窗中 23 窗发出草稿，其中 21 窗改写。对齐 16/16 个参考句尾后，整句完成等待 1286 / 3090 毫秒。
- Quality 字符错误率 19.49%，按分句范围估算首字 2129 / 4432 毫秒。21 窗中 15 窗发出草稿，其中 13 窗改写。对齐 16/16 个参考句尾后，整句完成等待 1366 / 3646 毫秒。

Apple 识别在原文上的表现较好，英译草稿改写频繁。桌面试用仍用 Qwen Fast。
