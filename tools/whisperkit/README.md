# WhisperKit 本地基准

这个命令行程序配合 Live 的 `tools/benchmark_live.py`，对已分段的日语 WAV 做识别。进程启动时加载一次模型，支持连续送入多段音频。程序不录音，不播放音频，也不会下载模型或分词器。

## 本地准备

使用 Apple Silicon、macOS 14 或更新版本以及 Swift 编译器。验证环境为 Swift 6.2.3。事先准备以下三个目录。

- [Argmax OSS Swift v1.2.0 源码](https://github.com/argmaxinc/argmax-oss-swift/tree/v1.2.0)，包含 `Sources/ArgmaxCore` 和 `Sources/WhisperKit`。
- [WhisperKit Core ML 模型](https://huggingface.co/argmaxinc/whisperkit-coreml)，选择多语种目录 `openai_whisper-small` 或 `openai_whisper-medium`。目录下需要完整的 `MelSpectrogram.mlmodelc`、`AudioEncoder.mlmodelc` 和 `TextDecoder.mlmodelc`，包括模型权重。
- 对应的 OpenAI 多语种分词器目录，包含 `tokenizer.json`、`tokenizer_config.json` 和 `config.json`。使用 [Small](https://huggingface.co/openai/whisper-small) 或 [Medium](https://huggingface.co/openai/whisper-medium) 中与模型匹配的文件。

从 Live 仓库根目录执行，将路径换成本机已有目录。

```sh
SOURCE=/path/to/argmax-oss-swift-1.2.0
MODEL=/path/to/openai_whisper-small
TOKENIZER=/path/to/whisper-small
tools/whisperkit/build.sh "$SOURCE" build/whisperkit
```

脚本使用 `swiftc -O` 编译上述两个模块。为了直接加载本地分词器，程序与 WhisperKit 源码编译在同一模块，使用该版本的内部初始化器。脚本不修改源目录，不需要 SwiftPM 下载依赖。

## 运行

安装 Live 与 Core 的开发环境后，准备 16 kHz 单声道 PCM16 日语 WAV，按原速运行三遍。

```sh
python tools/benchmark_live.py sample.wav --backend kit \
  --runner build/whisperkit/runner --asr "$MODEL" --tokenizer "$TOKENIZER" \
  --paced --repeat 3
```

只验证识别接口时，可以直接调用 Swift 程序。

```sh
printf '%s\t0\n%s\t1\n' first.wav next.wav | \
  build/whisperkit/runner "$MODEL" "$TOKENIZER"
```

标准输入每行由 WAV 路径、制表符和 `0` 或 `1` 构成。普通窗口用 `0`，需要逐词时间戳处理重叠的窗口用 `1`。默认计算选项允许在 CPU 和神经网络引擎上执行音频编码和文字解码，实际调度由 Core ML 决定。固定原声为日语，初始温度为 0，普通窗口最多回退 5 次，词对齐窗口关闭回退。采用 WhisperKit 自身的解码方式。

标准输出为 JSON Lines。直接调用时结果包含原文，保存日志前请注意隐私。

- `ready` 提供 `load_ms`。设备首次加载模型可能需要 Core ML 编译，建议与后续加载分开记录。
- `result` 中 `segments` 返回文本和时间，`words` 为词级信息。起止时间以当前音频窗口开头为零点，单位为秒。`elapsed_ms` 只统计 WhisperKit 转写调用，未计入 WAV 传输和 JSON 编码。观察实际使用延迟时还应计入分段、排队和输出。
- `peak_rss_mb` 为该进程启动以来的 RSS 峰值，按 MiB 换算。系统服务、Python 主进程和其他共享内存开销需分开考虑。
