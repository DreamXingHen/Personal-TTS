# 第三方组件与模型

本仓库自有代码按 [Apache-2.0](LICENSE) 发布。第三方源码、二进制文件、模型权重和样本各自遵循上游条款。此清单用于定位组件，不能代替随构建提供的许可与声明。

- Windows 便携运行环境使用 [CPython](https://docs.python.org/3/license.html)，保留运行目录内的 LICENSE.txt。数值计算使用 [NumPy](https://numpy.org/doc/stable/license.html)。
- 音视频工具包括 [FFmpeg](https://ffmpeg.org/legal.html)，推理工具使用 [llama.cpp / GGML](https://github.com/ggml-org/llama.cpp)。分发前应按实际构建选项检查适用许可、版权声明和对应源码的提供方式。
- 面板还使用 Tcl/Tk、[sounddevice](https://python-sounddevice.readthedocs.io/)、PortAudio、CFFI、SoundFile 和 [libsndfile](https://libsndfile.github.io/libsndfile/)。保留随包的许可、第三方声明及可替换的动态库。
- 合成与识别环境依赖见 [requirements-tts.txt](requirements-tts.txt)，包括 FastAPI、Uvicorn、SciPy、GGUF、tokenizers 和 ONNX Runtime。Qwen3-TTS 推理代码与原生库以各自来源为准。
- [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) 和 [X-ASR](https://github.com/Gilgamesh-J/X-ASR) 模型单独分发，发布量化版本前核对原始模型和量化文件条款。仅使用已获授权的音色、录音和原文。
