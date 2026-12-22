# Personal-TTS 环境与模型

## 解压运行

在 [Releases](https://github.com/DreamXingHen/Personal-TTS/releases) 的 Assets 下载 **Personal-TTS-Windows-x64.zip**，完整解压到可写短路径，双击 **Personal-TTS.exe** 直接打开面板。适用 Windows 10/11 x64 和 .NET Framework 4.8。启动器不联网下载，不检查 Release 标签或 ZIP 名称。

发送、接收和一对一实时互连可直接使用。本机和远端语音输入需要按需添加中英文转录模型。语音合成还需准备自己有权使用的 WAV 和同名原文 TXT，放入 voice 文件夹。软件不附示例音色。通过「面板右上角 → 环境与模型」查看缺失项。

主包包含面板运行文件和原生工具，无需预装 Python。GitHub 的 Source code / Code → Download ZIP 仅提供开发源码，未包含便携运行文件。

### 按需添加模型

把相应 ZIP 的内容直接解压到软件目录下的 models 文件夹，可从面板打开该目录。请避免多套一层同名文件夹。压缩包可改名，解压后的目录和文件名须保留。

| 功能 | 模型包 | 解压后的路径 |
| --- | --- | --- |
| 语音合成 | Qwen3-TTS-0.6B-Base-GGUF.zip | models/model-base-small/ |
| 中英文语音输入 | X-ASR-ZH-EN-INT8.zip | models/X-ASR-ZH-EN-INT8/ |

语音合成保留 embeddings 子目录和 tokenizer.json。语音输入模型包由 Apache-2.0 许可的 X-ASR Zipformer 中英双语 INT8 模型组成，解压后保留 `encoder-epoch-99-avg-1.int8.onnx`、`decoder-epoch-99-avg-1.onnx`、`joiner-epoch-99-avg-1.int8.onnx` 和 `tokens.txt`。推理使用 `requirements-tts.txt` 中已有的 ONNX Runtime、NumPy 和 SciPy，无需额外运行库或驱动。

### 本地语音合成与语音输入的 Python 环境

LiveWatch 和 Personal-TTS 各自管理软件目录里的 `.venv`，不要互相复制。仅把麦克风或播放声传给 LiveWatch 时，两端 Personal-TTS 都无需环境和模型。在 LiveWatch 的「环境与模型」点击「自动创建 .venv」，另外放入 LiveWatch 的唤醒和转录模型。

仅在使用 Personal-TTS 的快捷键转录或语音合成时执行以下步骤。

在面板打开「环境与模型」，点击「自动创建 .venv」。程序会优先查找本机官方 Python 3.13 x64。没有可用 Python 时，从 [Python 官网](https://www.python.org/downloads/windows/) 下载 `python-3.13.17-amd64.exe`，校验官方 SHA-256 后静默安装到 `runtime/python313`，随后创建 `.venv` 并执行 `pip install -r requirements-tts.txt`。安装过程不改系统 `PATH`，界面会显示进度和日志，并支持停止与重试。

首次准备需要联网，环境约占 300–400 MB。局域网收发、实时互连、混音、分轨、快捷键、录音和上屏与 `.venv` 独立。手动创建[虚拟环境](https://docs.python.org/zh-cn/3.13/library/venv.html)的命令仍可作为备用：

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-tts.txt
~~~

语音合成和语音输入共用这个虚拟环境。精简面板 Python 会自动调用 `.venv` 启动识别进程，是否常驻由「语音输入」页控制。已有兼容的完整运行环境可以继续使用。添加模型后按语音输入快捷键，会重新检测原先缺失的文件。

更换电脑或移动目录后请重新创建虚拟环境。环境不完整时可点击「修复 .venv」，依赖文件已存在但加载失败时可点击「校验并修复 .venv」。重建会先保留旧目录到 `.setup/venv-backup-*`。日志见 `log/environment.log`，Python 安装器日志见 `.setup/python-install.log`。若 Windows 正在安装 Python，停止操作会等待该步骤完成。

源码开发需要带 Tk 的 Python，原生推理 DLL 和 FFmpeg 可从主包恢复到 app/qwen3_tts_gguf/inference/bin。面板与 MCP 优先使用依赖齐全的 .venv，再兼容原有完整 python 目录。语音输入使用同一环境中的 `onnxruntime`、`numpy` 和 `scipy`，无需额外运行库或驱动。

如缺少 py 命令，可直接使用官网安装版 python.exe 的完整路径创建环境。请勿用面板内置的精简解释器创建虚拟环境。单独复制 EXE 无法启动。开发者可运行 setup/Build.ps1 构建启动器，无需发布标签或下载清单。

## Windows 发布

普通整数 PCM 仍走内置解码，浮点和压缩 WAV 按需调用 [SoundFile 0.14.0](https://pypi.org/project/soundfile/0.14.0/)。打包时保留面板的 NumPy、CFFI，并在主包 `python/Lib/site-packages` 中按对应发行包的 `RECORD` 清单保留以下 Windows x64 运行文件与许可。

- `soundfile.py`、`_soundfile.py`、`_soundfile_data/`（含 [libsndfile 1.2.2](https://github.com/libsndfile/libsndfile/tree/1.2.2) DLL 与 COPYING）、`soundfile-0.14.0.dist-info/`、`licensing/license_notes.md`。
- `typing_extensions.py`、`typing_extensions-4.16.0.dist-info/`，包括 licenses 子目录。

请在不含 `.venv` 的解压目录运行 `.\python\python.exe -B -E -s -m unittest discover -s tests -p test_wav_compat.py` 验证组件齐全。

主程序 ZIP 包含控制面板、源码、精简便携 Python 运行环境和本地推理所需原生工具，不包含 `.venv`、模型和个人音色。Release 另附两个可选模型包：`Qwen3-TTS-0.6B-Base-GGUF.zip` 和 `X-ASR-ZH-EN-INT8.zip`。用户只需将模型解压或复制到 `models`，再在面板点击一次「自动创建 .venv」。缺少环境或模型时面板仍可正常打开，局域网通讯独立工作。

## 应用图标

`assets/app.svg` 是图标原稿，`assets/mark.png` 用于展示。构建启动器时请保留 `assets/app.ico`，执行 `setup/Build.ps1` 会将多尺寸图标嵌入 EXE。
