# Personal-TTS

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

语音合成保留 embeddings 子目录和 tokenizer.json。语音输入来自 [X-ASR](https://github.com/Gilgamesh-J/X-ASR)，是 Apache-2.0 许可的中英双语 INT8 模型，约 175 MB，支持中文、英文、英文大小写和常用标点。模型使用 `requirements-tts.txt` 中已有的 ONNX Runtime、NumPy 和 SciPy 推理。

### 本地语音合成与语音输入的 Python 环境

LiveWatch 和 Personal-TTS 各自管理软件目录里的 `.venv`，不要互相复制。仅把麦克风或播放声传给 LiveWatch 时，两端 Personal-TTS 都无需环境和模型。在 LiveWatch 的「环境与模型」点击「自动创建 .venv」，另外放入 LiveWatch 的唤醒和转录模型。

仅在使用 Personal-TTS 的快捷键转录或语音合成时执行以下步骤。

打开面板右上角的「环境与模型」，点击「自动创建 .venv」。程序会优先复用本机已安装的官方 Python 3.13 x64。未找到时，从 [Python 官网](https://www.python.org/downloads/windows/) 下载 Python 3.13.17 x64 官方安装包并校验 SHA-256，安装到软件目录下的 `runtime/python313`，不修改系统 `PATH`。随后自动创建 `.venv` 并安装 `requirements-tts.txt` 中的依赖。窗口会显示下载、安装、停止和日志，失败后可以直接重试。

首次准备环境需要联网，虚拟环境和依赖约占 300–400 MB。语音合成与语音输入共用这个 `.venv`。局域网收发、实时互连、混音、分轨、全局快捷键、录音和文字上屏使用内置面板运行环境，与 `.venv` 独立。

也可以在 EXE 所在目录手动创建[虚拟环境](https://docs.python.org/zh-cn/3.13/library/venv.html)作为备用方式：

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-tts.txt
~~~

环境就绪后，把解压好的模型文件夹放入 `models` 即可。面板开着也可以添加模型，下一次按语音输入快捷键会自动复查缺失项。已有兼容的完整运行环境可以继续使用，无需重复安装。

移动目录或更换电脑后，请重新创建虚拟环境。遇到依赖无法加载时，点击「校验并修复 .venv」。重建前会把旧环境保留在 `.setup/venv-backup-*`，安装日志见 `log/environment.log`。停止时若 Windows 正在安装 Python，会先等待该步骤完成。

本地语音合成和局域网音频收发工具。提供控制面板、HTTP 服务和 stdio MCP 服务，合成依赖和模型按需添加。

## 快速开始

1. 保留完整目录结构，双击 `Personal-TTS.exe`，也可以使用 `打开控制面板.bat`。
2. 仅使用局域网通讯可跳过这一步。语音合成和语音输入前，先在「环境与模型」点击「自动创建 .venv」。语音合成还需按 [音色设置](voice/README.md) 放入自己有权使用的 WAV 和同名 TXT。在「语音合成」页点击「启动服务」，等待就绪后输入文字、选择播放目的地，再点击「播放」。服务启动后，同一按钮显示「停止服务」。
3. 在「局域网通讯」页选择「接收」「发送」或「实时互连」，再点击「启动」或「暂停」。IP、端口、配对码和设备在「设置 → 通讯设置」中。
4. 要在任意文本框中口述文字，在「语音输入」页设置快捷键和录音来源，然后点击文本框并按全局快捷键。再次按下结束并自动上屏。
5. 要把控制面板合成的语音发到另一台电脑，请选择“局域网播放”，并在通讯设置中填写对方信息。接收端须先开启接收。

点击主界面右上角的「设置」进入设置页。语音设置里可以选音色、切换流式或整句合成并保存 WAV。点击左上角的「返回」，可回到原先的页面。

参考音色放在 `voice/`：每个 `名称.wav` 需要同名 `名称.txt`，文本为音频原话、使用 UTF-8 编码。控制面板可在模型未启动时显示有效音色；添加后点击“刷新音色”。

[局域网配置与排查](LAN.md) · [MCP 使用指南](MCP使用指南.md)

## 语音输入

「语音输入」把说话内容在本地转成中英文文字，并直接输入开始时的文本框。无需虚拟声卡、内核驱动或管理员权限，也不依赖语音合成模型。

1. 将 `X-ASR-ZH-EN-INT8.zip` 解压到 `models`，使 `models/X-ASR-ZH-EN-INT8/` 中包含编码器、解码器、连接器和 `tokens.txt`。
2. 打开「语音输入」。默认快捷键是 `Ctrl+Alt+Space`，可直接填写并保存，也可点「录制按键」重新录入。普通按键必须搭配 Ctrl、Alt、Shift 或 Win，F12 为 Windows 保留键。
3. 选择「本机麦克风」或「远端麦克风」，点击要输入文字的文本框，再按全局快捷键。悬浮窗显示录音电平和计时，再次按下快捷键结束，转录文字会输入开始时的目标窗口。
4. 「本机麦克风」使用「设置 → 通讯设置」里选择的麦克风。「远端麦克风」从正在运行的「实时互连」或「接收」读取远端麦克风分轨，需要先启动通讯并在两端勾选「双端分轨」。远端发送端还需勾选「发送麦克风」。
5. 开始后如果目标窗口失去焦点，文字会复制到剪贴板。管理员窗口、游戏或安全控件阻止 Windows 模拟输入时，文字也会复制到剪贴板，可手动粘贴。

模型首次使用时加载，随后保持常驻；也可以在页面点「预加载模型」提前加载。当前实现采用单线程 CPU INT8 推理，60 秒录音会在达到上限时自动结束。全局快捷键通过 Windows `RegisterHotKey` 注册，文字通过 `SendInput` 的 Unicode 模式输入。

## 单向发送

通讯中的 WAV 播放支持 8、16、24、32 位整数 PCM、32/64 位浮点、IMA ADPCM、Microsoft ADPCM、A-law 和 μ-law 等编码。接收端完整解压新版主包即可播放，无需模型或 `.venv`。单个文件最大 32 MiB，时长不超过 10 分钟。扩展格式解码为浮点数据后最大 512 MiB。语音合成默认输出 16 位 PCM。

接收端选「接收」并启动。发送端在「通讯设置」填写接收端 IP、端口和相同的配对码，回到「局域网通讯」选「发送」。勾选「发送麦克风」可发送麦克风声音。在「发送播放声音」选择「指定软件」或「所有软件播放」可发送电脑声音。两路可以单独发送，也可以同时发送。选好音源再点「启动」。

「发送」和「实时互连」共用上次选择的音源。传输中点「麦克风静音」可单独静音麦克风。要切换音源，先点「暂停」。

## LiveWatch 联动与通讯音量

两端更新后，可以在「局域网通讯」同时开启「双端分轨」。单向「发送 → 接收」和双向「实时互连」均可使用。游戏机上勾选发送麦克风，按需再选游戏或所有软件播放。接收端默认混合监听，LiveWatch 的「语音 → 语音来源」可单独选「Personal-TTS · 远端麦克风」或「远端播放声」。如果两端版本不同，请关闭分轨以保留旧版混音协议。单独开启接收端分轨无法拆分旧版混音。

在「通讯音量」调节发送麦克风、发送播放声和本地播放音量。降到 0 可静音，超过 100% 会放大声音并可能削波。「恢复 100%」同时重置三路音量。调低本地播放不会改变交给 LiveWatch 的分轨内容。分轨时，收到的两路声音会在本机当前 Windows 会话的命名共享内存中短暂缓存，其他本地程序也有可能读取。接收时只允许一路分轨发布，关闭通讯后停止发布。

「互连断线重连」可选。等待方记住本次首次配对的 IP，连接中断约两秒后尝试重连，点击暂停可停止。等待时可用「测试连接」，测试不会占用配对位置。单实例软件关闭后其播放轨暂时静音，程序定期尝试连接同名软件。按进程号选定的实例须重新选择。正常退出会保存模式、角色、设备、音量等设置，配对码不会写入配置。

## 实时互连

1. 两台电脑都使用支持「实时互连」的版本。在「设置 → 通讯设置」填写相同的端口和配对码，并选择麦克风与播放设备。连接方填写等待方的局域网 IPv4。等待方也可以填写对方 IP，将配对限定到该地址。
2. 两端进入「局域网通讯 → 实时互连」。一台选「等待对方」并启动，另一台选「连接对方」并启动。配对完成后，同一条连接同时传输两端的声音，仅允许一台对端。
3. 每台可以发送麦克风、指定软件的播放声或所有软件播放声。麦克风和播放声可以同时发送，也可关闭两路，仅收听。连接中可单独静音麦克风。按「暂停」会结束整条连接。未启用自动重连时，断开后按步骤 2 重新配对。

要同时发送麦克风和游戏声音，勾选「发送麦克风」，并将「发送播放声音」设为「所有软件播放」或「指定软件」。两台电脑分别设定各自的发送音源。正常退出后会记住音源选择。

「通讯设置」里的「停止播放」只停止本机播放对方的声音，不影响互连发送和远端语音输入继续读取分轨。再次点击「恢复播放」即可继续收听。如果有多个同名软件实例，「刷新软件」后可通过进程号和窗口标题选中其中一个。该实例重启后需重新选择。

「所有软件播放」会排除这台 PersonalTTS 自己播放的声音，避免把收到的声音通过系统取音回传。两端使用耳机可减少麦克风收进扬声器声音。软件取音需要支持 WASAPI 进程回环的 Windows（内部版本 20348 起）。配对码用于双端验证，音频在可信局域网内传输，内容未加密。 [Microsoft 进程回环文档](https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/applicationloopbackaudio-sample/)

实时互连独立于模型，双方均可只打开控制面板。需要用原有「局域网播放」或 `lan_send_tts` 单独向另一台电脑播报时，目标端使用原有「接收」模式。

## 构建 EXE 与同步范围

在仓库根目录用 PowerShell 构建启动器。运行时把 EXE 放在便携目录根目录。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup\Build.ps1
```

便携包包含 `app/process-audio.exe`。需要重建时，按 [process_audio.cpp](scripts/process_audio.cpp) 开头的 x64 MinGW-w64 命令编译。

源码、说明、测试、启动脚本及 EXE 同步到本机 GitHub 工作目录。发布包不含任何示例音色。个人录音和对应原文仅保存在本机，默认不会提交。

| 保留在运行环境的内容 | 同步说明 |
|---|---|
| `python/`、`app/qwen3_tts_gguf/inference/bin/` | 主包内含面板运行文件和本地推理所需的原生工具。 |
| `models/` | 按需添加的本地模型：语音合成放入 `models/model-base-small/`，语音输入放入 `models/X-ASR-ZH-EN-INT8/`。 |
| `out/`、`log/`、`app/log/` | 本机合成输出、通讯设置和日志，可能含 IP、目录路径和个人语音。 |
| `启动.bat.orig-lf`、临时文件及缓存 | 本机备份或生成文件，启动使用当前版本的 `启动.bat`。 |

## 目录

| 路径 | 用途 |
| --- | --- |
| `python/` | 便携 Python 运行环境 |
| `app/panel.py`、`app/dictation_panel.py` | 控制面板，含语音合成、局域网通讯、语音输入和通讯音量标签页 |
| `app/dictation.py`、`app/dictation_worker.py`、`app/windows_input.py` | 本机/远端中英文听写、ONNX 推理、后台识别进程、全局快捷键和 Windows 文字输入 |
| `app/environment_setup.py`、`app/environment_panel.py` | 自动下载官方 Python、创建 `.venv`、安装依赖和进度日志界面 |
| `app/server.py` | TTS HTTP 服务 |
| `app/mcp_server.py` | stdio MCP 服务器 |
| `app/lan_audio.py`、`app/lan_duplex.py`、`app/audio_tracks.py`、`app/process-audio.exe`、`app/lan_vendor/` | 局域网通讯与音频采集、播放依赖 |
| `models/` | TTS 与听写模型；删除后局域网通讯仍可独立工作 |
| `voice/` | 参考音频及对应文本 |
| `out/`、`log/` | 输出和本次运行日志；复制给其他人前请检查内容 |

## 注册 MCP

MCP 服务器通过 **stdio** 运行，标准输出只用于 JSON-RPC。以软件位于 `D:\Personal-TTS` 为例，支持 stdio 的客户端可使用：

```json
{
  "mcpServers": {
    "xingmeng": {
      "command": "D:\\Personal-TTS\\python\\python.exe",
      "args": ["D:\\Personal-TTS\\app\\mcp_server.py"],
      "env": {"PYTHONUTF8": "1"}
    }
  }
}
```

各宿主的配置格式不同，以上仅是常见格式示例。复制到另一台电脑后，修改 `command` 和 `args` 为该机实际绝对路径，重新连接 MCP 客户端。MCP 的音频设备、进程和文件路径均位于运行此服务器的电脑上。

不打开控制面板也可使用 MCP：客户端启动 MCP 进程后，调用 `speak`、`play` 或 `lan_send_tts` 会按需静默启动模型。由 MCP 自动启动的模型默认在最后一个操作结束后空闲 900 秒（15 分钟）关闭；生成、流式传输和其他 POST 操作期间不计为空闲。`XINGMENG_IDLE_SECONDS` 可设置秒数，`0` 表示不自动关闭；只影响按此设置启动的新模型进程。控制面板或其他方式启动的现有模型不会被 MCP 改成自动关闭。模型关闭后，下次合成会重新加载。MCP 轻量进程由客户端管理，为保持工具可调用不会因模型空闲自行退出；局域网接收不依赖模型。

可选环境变量：`XINGMENG_PORT` 指定 TTS HTTP 端口；`XINGMENG_HOST` 指定 HTTP 地址（默认 `127.0.0.1`）；`XINGMENG_OUT` 指定默认输出目录；`XINGMENG_VOICE` 可指定启动音色。默认端口为 `9880`：本机若因 Windows 保留端口而返回 10013，面板和 MCP 会使用 `19880`。显式自定义端口时，请保持控制面板、服务和 MCP 配置一致。`启动.bat` 默认使用 9880，也可通过命令行传端口，例如 `启动.bat 19880`。

## MCP 工具

完整的逐项参数、返回字段、调用示例及 Agent 操作流程见 [MCP 使用指南](MCP使用指南.md)。以下为功能速查；使用时请以客户端发现的工具定义和实际返回为准。

工具发现使用 `tools/list`，调用使用 `tools/call`。成功时内容为 JSON 文本；工具执行失败时 `isError=true`，内容是错误文本。语音合成会按需启动本机模型服务；`tts_voices` 和 `tts_refresh_voices` 在服务停止时只扫描本地，不加载模型。

| 工具 | 作用和主要参数 |
| --- | --- |
| `tts_health` | 查看 TTS 服务是否运行、就绪及其状态；不自动启动 |
| `tts_start` / `tts_stop` | 启动并等待就绪 / 停止本机服务；停止会中断正在进行的合成 |
| `tts_voices` | 查询音色；离线时返回本地有效音色和跳过原因 |
| `tts_refresh_voices` | 刷新运行中服务的音色；未启动时仅本地扫描 |
| `tts_set_voice` | 设置服务的默认音色；必填 `voice`，服务未运行时会启动 |
| `speak` | 合成 WAV；必填 `text`，可选 `voice`、`language`、`temperature`、`seed`、`max_steps`、`out_dir`、`filename` |
| `play` | 合成并在服务器所在电脑的扬声器播放；必填 `text`，可选 `voice`、`language`、`temperature`、`seed` |
| `lan_status` | 查看本机 IPv4 和本 MCP 进程管理的接收器、麦克风状态 |
| `lan_devices` | 列出可用音频设备与编号 |
| `lan_receive_start` / `lan_receive_stop` | 开启 / 停止本 MCP 进程的接收器；开启必填 `pairing_code`，可选 `port`、`host`、`output_device` |
| `lan_test` | 测试接收端或等待配对的互连端。必填 `ip`、`pairing_code`，可选 `port` |
| `lan_send_wav` | 向对方发送本机 WAV 并等待播放完成；必填 `ip`、`pairing_code`、`file`，可选 `port` |
| `lan_send_tts` | 合成后向对方发送；必填 `ip`、`pairing_code`、`text`，可选 `port`、`voice`、`language`、`temperature`、`seed`、`max_steps` |
| `lan_mic_start` / `lan_mic_stop` | 开始 / 停止发送本机麦克风；开始必填 `ip`、`pairing_code`，可选 `port`、`input_device`、`duration_seconds` |

局域网端口默认 `18654`。`lan_mic_start` 默认最多 60 秒，可指定 1–300 秒；返回“启动中”并不代表连接成功，请用 `lan_status` 检查。`lan_send_wav` 支持最大 32 MiB 的 WAV 文件。发送目标限局域网 IPv4。

普通音频接收支持多个连接同时播放，声音会混合；单个接收器最多同时处理 32 个连接（包括测试连接），设备能力和系统资源也可能限制并发。MCP `speak` 默认使用精确到秒的文件名，重名时自动追加序号，实际文件路径以返回的 `file` 为准。

控制面板的局域网流式播放会等待接收端返回播放结果；两台电脑须使用支持播放确认的新版软件。新版接收端仍支持旧版发送端和麦克风，旧版接收端无法确认新版流式播放；遇到未确认提示请更新接收端。其他 WAV 发送方式不受此变化影响。

流式连接在通过验证后不会因为 10 秒没有音频而自动断开，模型生成下一段期间可以继续等待。停止接收会关闭连接；异常断网由 TCP 保活检测，具体检测时间受操作系统和网络影响。

例如 MCP 客户端调用 `tools/call`：

```json
{"name":"lan_send_tts","arguments":{"ip":"192.168.1.20","port":18654,"pairing_code":"两端相同的配对码","text":"你好。","voice":"xingmeng"}}
```

先在对方控制面板开启接收并填写相同配对码。配对码用于验证，**音频内容没有加密**，仅在可信局域网使用。不要把真实配对码写进公开文档。若使用 `lan_receive_start`，接收器由 MCP 进程持有；界面接收器和 MCP 接收器相互独立，同一端口不能同时占用。MCP 重启后需重新开启其接收器。控制面板的“局域网播放”选项不改变 `speak` 或 `play` 的行为，MCP 应使用 `lan_send_tts`。

## 协议和已知限制

服务器使用逐行 JSON-RPC 的 stdio 传输，支持 `initialize`、`ping`、`tools/list`、`tools/call`。已实现的协商版本为 `2024-11-05`、`2025-03-26`、`2025-06-18`；客户端请求其他版本时回退到 `2025-06-18`，客户端应自行判断是否兼容。工具请求可并发处理，最多 8 个；不支持请求级取消、进度通知或 MCP 流式音频工具。HTTP `/tts/stream` 和控制面板的流式播放仍可使用。更换工具实现后需要重新连接 MCP 客户端以刷新工具列表。

## 排障与测试

- 启动失败：查看 `log/mcp-model.log`、`log/panel-model.log` 和 `log/engine.log`；核对模型和端口。`tts_start` 在子进程提前退出时返回错误。
- 查不到音色：确保 WAV 和同名 TXT 同在 `voice/`，文本非空且为 UTF-8，然后调用 `tts_refresh_voices`。
- 局域网无法连接：核对接收端已启动、IP、端口和配对码；再检查 Windows 专用网络防火墙及两端网络。对讲优先选择真实麦克风并使用耳机。
- MCP 工具未更新：重新连接 MCP 客户端。网关自带的 `tts` 域与本服务的合成和状态功能有重叠，局域网工具属于本服务。
- `D:\Personal-TTS` 只在本机生效；复制后请使用新路径。之前生成的 ZIP 是制作时的快照，不会自动包含后续改动。

在 PowerShell 中执行离线回归测试（部分测试使用本机回环端口，不加载模型）：

```powershell
$env:PYTHONPATH = "$PWD\app"
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

双电脑实际对讲、网络延迟和防火墙行为需要在目标环境验证。`使用说明.txt` 提供简明入门，详细说明以本 README 和 MCP 使用指南为准。

## 日志

软件根目录的 `log/` 保存当前或最近一次运行的日志：`panel.log` 记录控制面板及其局域网通信，`mcp.log` 记录 MCP 工具和其局域网通信，`engine.log` 记录模型引擎，`panel-model.log` / `mcp-model.log` 记录对应方式启动的模型服务输出。每个组件启动时覆盖自己的上一份日志；其他组件的日志不会因此清空。若同一组件并行运行，后启动的实例使用带进程号的独立文件，避免覆盖正在使用的日志。`.lock` 文件用于区分并行实例。旧 `app/log/` 不自动删除。

日志可能包含本机路径、IP、音色或引擎诊断信息，发送给他人前请自行检查；不会主动记录配对码。MCP 标准输出仍只用于协议，诊断也会输出到客户端的标准错误。可选环境变量 `XINGMENG_LOG_DIR` 指定日志文件夹；修改后需重启对应进程。
