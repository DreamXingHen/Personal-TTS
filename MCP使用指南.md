# MCP 使用指南

> 主程序包可直接使用局域网工具。本地合成和语音输入可在控制面板「环境与模型」点击「自动创建 .venv」，模型按需放入 `models`。MCP 不会自行下载安装，详见 [解压运行](README.md#解压运行)。

本文同时供人和 Agent 使用，描述此软件自带的 `xingmeng-tts` MCP 服务器。首次安装和界面操作见 [README.md](README.md)。以当前服务器返回的 `tools/list` 为工具定义的准确信息；不同 MCP 客户端的界面和工具名前缀可能不同。

LiveWatch 和 Personal-TTS 各自管理软件目录里的 `.venv`，不要互相复制。仅把麦克风或播放声传给 LiveWatch 时，两端 Personal-TTS 都无需环境和模型。在 LiveWatch 的「环境与模型」点击「自动创建 .venv」，另外放入 LiveWatch 的唤醒和转录模型。

局域网 WAV 播放支持 8/16/24/32 位整数 PCM、32/64 位浮点、IMA ADPCM、Microsoft ADPCM、A-law 和 μ-law 等编码。接收端完整解压新版主包即可使用，无需模型或 .venv。文件最大 32 MiB，时长不超过 10 分钟，扩展格式解码后最大 512 MiB。

## 开始之前

1. 在运行本软件的 Windows 电脑上配置 README 中的 stdio MCP 条目，启动或重连客户端；无需先打开控制面板。路径和音频设备指 **MCP 服务器所在电脑**。
2. 本地合成需要模型和参考音色。每个音色由 `voice/名字.wav` 和同名 `voice/名字.txt` 组成，TXT 是参考音频原话，编码为 UTF-8。
3. 局域网接收、发送已有 WAV、发送麦克风无需模型；文字转语音发送需要发送端有模型。接收端可只运行控制面板，也可启动其 MCP 接收器。
4. 局域网两端需可互访，接收端先开启接收；发送端填写接收端 IPv4、端口和相同配对码。声音未加密，只在可信局域网使用。防火墙可能需要允许接收端入站。

不必打开控制面板：MCP 客户端启动服务器后，合成工具会按需启动模型，`speak` 的 `out_dir` 和 `filename` 可指定输出位置。由 MCP 自动启动的模型在最后一次 POST 操作结束后空闲 15 分钟自动关闭；运行中的操作和流式传输不计为空闲。可在 MCP 环境中设 `XINGMENG_IDLE_SECONDS`（秒，`0` 禁用，默认 `900`）；已运行服务不受新设置影响。模型关闭后会按需重启，轻量 MCP 进程由客户端管理。界面或其他方式启动的服务不自动套用该设置。

## Agent 使用约定

- 通过 `tools/list` 发现工具，通过客户端提供的工具调用接口传入名称和 `arguments`；文中 JSON 是 **`tools/call` 的 params 对象**，不是完整的 JSON-RPC 消息。按客户端要求构造调用，不要将这些 JSON 当 shell 命令运行。规范参见 [MCP 官方客户端指南](https://ts.sdk.modelcontextprotocol.io/v2/get-started/first-client.html)。
- 先确定目的：保存文件用 `speak`，本机扬声器用 `play`，实时互连用 `play` 的 `target`，单独的接收端用 `lan_send_tts`，发送已有文件用 `lan_send_wav`。控制面板“局域网播放”选项不控制 MCP 的 `speak`、`play`。
- 发布版不含示例音色。合成前按[音色设置](voice/README.md)添加文件。选择音色前调用 `tts_voices`，使用返回的实际名称，不要假设示例名称存在。指定 `voice` 的合成会改变共享 TTS 服务当前默认音色；与界面或其他客户端共用时要考虑这个影响。
- `lan_status` 只查看当前 MCP 进程启动的接收器和麦克风；无法反映控制面板或另一个 MCP 进程的状态。进程退出后，该进程的接收和麦克风发送会停止。控制面板和 MCP 的接收器同端口不能同时监听。
- 「实时互连」、双端分轨、断线重连和三路音量由控制面板管理，MCP 麦克风发送保持单路。要给 LiveWatch 提供远端麦克风和播放声，请用两端面板开启分轨，详见[局域网配置](LAN.md)。通过 MCP 发送 TTS、WAV 或麦克风时，对端仍使用「接收」或 `lan_receive_start`。等候互连配对和 MCP 接收器需使用不同端口。
- 工具成功返回 `isError: false`，`content` 中是 JSON 文本；失败返回 `isError: true`，文本以“调用失败：”开头，并非 JSON。未知工具等协议级错误在 JSON-RPC `error` 中。不要仅凭调用结束判断业务成功，尤其麦克风启动需要再查看状态。
- 慎用 `tts_stop`：它会停止本机共享服务并中断合成。`speak` 默认使用精确到秒的时间命名，文件名重名时自动追加 `_1`、`_2` 等，不覆盖已有文件；返回 `file` 为实际路径。此服务最多同时处理 8 个工具调用，不支持请求级取消、进度通知。

## 通用参数

下面“可选”表示可省略；默认值为当前实现的行为。客户端支持工具发现时，也可查看每个工具的 `inputSchema`。服务端没有为所有参数定义明确的数值范围，不应据此假定无限范围。

| 参数 | 类型 | 含义与默认值 |
| --- | --- | --- |
| `text` | 字符串 | 必填时不能为空；要合成的文字。 |
| `voice` | 字符串 | `tts_voices` 返回的名称。省略使用服务当前音色；显式指定会切换服务当前音色。 |
| `language` | 字符串 | 默认 `chinese`；传给 TTS 后端，是否支持其他值取决于后端。 |
| `temperature` | 数字 | 默认 `0.6`；采样温度，影响随机变化。 |
| `seed` | 整数 | 默认 `42`；随机种子。 |
| `max_steps` | 整数 | 默认 `400`；推理步数上限，仅 `speak` 和 `lan_send_tts` 声明支持。 |
| `ip` | 字符串 | 发送目标 IPv4，限 10/8、172.16/12、192.168/16、169.254/16 或 127/8；`127.0.0.1` 是本机，不是另一台电脑。 |
| `port` | 整数 | 发送目标默认 `18654`，范围 1–65535；接收监听还允许 `0` 申请临时端口，需从返回值取得实际端口。 |
| `pairing_code` | 字符串 | 非空且须与接收端一致；配对码不加密音频。 |
| `input_device` / `output_device` | 整数 | 可选音频设备索引；用 `lan_devices` 查询，省略使用系统默认设备。 |

## 逐项工具参考

示例的 IP、文件路径、音色和配对码只是占位值，请替换。`{}` 表示无参数。返回字段为当前主要字段，服务健康信息可能随版本变化。

### 模型与音色

| 工具 | 参数 | 成功时返回及效果 |
| --- | --- | --- |
| `tts_health` | `{}` | 不启动服务。未运行返回 `running:false`、`hint`；运行中含 `running:true`、`endpoint`、`ready`、`voice`、`voices`、`pid`、`load_seconds` 等。 |
| `tts_start` | `{}` | 启动或复用服务并等待就绪；返回 `running`、`endpoint`、`health`。首次加载可能较慢。 |
| `tts_stop` | `{}` | 停止本机服务，返回 `running:false` 和 `message`；后续合成可再次启动。仅允许本机地址。 |
| `tts_voices` | `{}` | 返回 `count`、`voices`、`source`；服务关闭时 `source:local` 且有 `skipped`，只扫描文件、不加载模型。`voices` 以音色名为键，值含 `file`、`text`。 |
| `tts_refresh_voices` | `{}` | 服务运行时返回 `voices` 名称列表、`skipped`、当前 `voice`；未运行时返回与离线 `tts_voices` 相同结构。添加文件后使用。 |
| `tts_set_voice` | 必填 `voice` | 切换共享服务音色；未启动时先启动模型。返回 `ok`、`voice`。 |

```json
{"name":"tts_voices","arguments":{}}
```
```json
{"name":"tts_set_voice","arguments":{"voice":"实际音色名"}}
```

### 本机合成和播放

| 工具 | 参数 | 成功时返回及效果 |
| --- | --- | --- |
| `speak` | 必填 `text`；可选 `voice`、`language`、`temperature`、`seed`、`max_steps`、`out_dir`、`filename` | 生成 WAV。返回 `file`、`bytes`、`voice`、`audio_seconds`、`first_audio_ms`、`rtf`、`wall_seconds`、`text_chars`、`sample_rate`。`out_dir` 默认软件的 `out/`（或 `XINGMENG_OUT`），建议传绝对路径；`filename` 自动补 `.wav`。 |
| `play` | 必填 `text`；可选 `voice`、`language`、`temperature`、`seed`、`target` | 默认在运行 TTS 服务的电脑直接播放，等待播放完成。返回 `played`、`played_on_host`、`voice`、`audio_seconds`、`wall_seconds` 等；不保存 WAV 文件。 |

两者在服务未就绪时会尝试启动模型。`rtf` 是合成耗时与音频时长之比，较低表示更快；音频时长、延迟和耗时分别以秒、毫秒、秒计。文件返回路径位于 MCP 服务器电脑，客户端不一定能直接访问。

```json
{"name":"speak","arguments":{"text":"你好，欢迎使用Personal-TTS。","voice":"实际音色名"}}
```
```json
{"name":"play","arguments":{"text":"这段声音在本机播放。"}}
```

### 让已配对的另一台电脑播放

可在「设置 → 通用与关于」选择面板启动时自动启动 TTS 模型和局域网通讯。MCP 的 `play` 可以复用面板自动建立的实时互连。独立的 `lan_*` 工具仍需按原参数提供配对码，不读取面板保存在 `out/lan_settings.json` 的明文配对码。

```json
{"name":"play","arguments":{"text":"准备好了","target":"remote"}}
```

`target` 默认 `local`。选 `remote` 仅发送，`both` 同时在本机播放。请先打开同目录的控制面板并完成实时互连。MCP 通过仅限本机的临时端口和随机令牌复用该连接，无需重新提供配对码。返回 `target`、`sent_to_peer`、`played_on_host` 和 `wall_seconds`。发送结果表示已送入互连音频流，不能确认对方扬声器是否静音。连接变化时请确认设备后重新调用。更新后需重新连接 MCP 客户端。

### 局域网接收与设备

| 工具 | 参数 | 成功时返回及效果 |
| --- | --- | --- |
| `lan_status` | `{}` | 返回 `local_ipv4`，以及 `receiver` 的 `active`、`port`、`status` 和 `microphone` 的 `active`、`status`；仅当前 MCP 进程。 |
| `lan_devices` | `{}` | 返回 `devices` 列表：`index`、`name`、输入通道数 `inputs`、输出通道数 `outputs`。选择对应通道数大于零的设备。 |
| `lan_receive_start` | 必填 `pairing_code`；可选 `port`（默认 18654）、`host`（默认 `0.0.0.0`，也可设 `127.0.0.1` 只供本机）、`output_device` | 开启当前 MCP 的接收播放；返回 `active`、`host`、实际 `port`、`local_ipv4`、`note`。无需模型。 |
| `lan_receive_stop` | `{}` | 停止当前 MCP 接收器，返回 `active:false`。不停止控制面板接收器。 |

```json
{"name":"lan_receive_start","arguments":{"pairing_code":"示例配对码","port":18654}}
```
```json
{"name":"lan_receive_stop","arguments":{}}
```

### 局域网发送

| 工具 | 参数 | 成功时返回及效果 |
| --- | --- | --- |
| `lan_test` | 必填 `ip`、`pairing_code`；可选 `port` | 验证接收端或正在等待配对的互连端，成功只说明可连接且配对码正确，不代表已建立互连或对方支持分轨。返回 `connected`、`ip`、`port`，不播放声音。 |
| `lan_send_wav` | 必填 `ip`、`pairing_code`、`file`；可选 `port` | 发送服务器所在电脑的 WAV 文件并等待对方播放完成，最大 32 MiB；返回 `sent`、`ip`、`port`、`bytes`、绝对 `file`。无需模型。 |
| `lan_send_tts` | 必填 `ip`、`pairing_code`、`text`；可选 `port`、`voice`、`language`、`temperature`、`seed`、`max_steps` | 合成 WAV 并发送、等待播放完成；生成音频限 32 MiB。返回 `sent`、`ip`、`port`、`bytes`、`synthesis_seconds`。需要发送端模型。 |
| `lan_mic_start` | 必填 `ip`、`pairing_code`；可选 `port`、`input_device`、`duration_seconds` | 启动后台麦克风发送；时长默认 60 秒，范围 1–300 秒。返回 `started`、`state`、`duration_seconds`、`note`；启动中不代表连接成功，须查 `lan_status`。无需模型。 |
| `lan_mic_stop` | `{}` | 请求停止当前 MCP 的麦克风发送，等待最多 5 秒；返回 `active`、`status`，若仍为 `active:true` 可稍后再查。 |

```json
{"name":"lan_test","arguments":{"ip":"192.168.1.20","port":18654,"pairing_code":"示例配对码"}}
```
```json
{"name":"lan_send_wav","arguments":{"ip":"192.168.1.20","pairing_code":"示例配对码","file":"D:\\Personal-TTS\\out\\example.wav"}}
```
```json
{"name":"lan_send_tts","arguments":{"ip":"192.168.1.20","pairing_code":"示例配对码","text":"你好。","voice":"实际音色名"}}
```
```json
{"name":"lan_mic_start","arguments":{"ip":"192.168.1.20","pairing_code":"示例配对码","duration_seconds":60}}
```
```json
{"name":"lan_mic_stop","arguments":{}}
```

## 常见操作流程

**生成本机文件**：`tts_voices` → 根据结果选音色 → `speak` → 读取返回的 `file`。无需提前调用 `tts_start`。要试听用 `play`。

**合成并在另一台电脑播放**。接收端可在「设置 → 通讯设置」查看本机 IP，再到主窗口「局域网通讯」选择「接收」并启动。也可以在接收端 MCP 调用 `lan_receive_start`。发送端先调用 `lan_test`，再调用 `lan_send_tts`。两端使用相同的配对码和端口。`lan_status` 只显示调用所在 MCP 进程的状态。

**仅接收，无模型**：接收端开启控制面板通讯页的接收，或通过其 MCP 的 `lan_receive_start` 开启接收。另一台电脑可以发送已有 WAV 或麦克风；要把文字转换成语音，发送端需要模型。不要在接收端启动模型。

**麦克风单向发送**：接收端开启接收 → 发送端 `lan_devices`（可选）→ `lan_mic_start` → `lan_status` 检查是否连接或报错 → `lan_mic_stop`。双向对讲需要两端分别开启接收并各自向对方发送；使用耳机可减少回声。

接收端可同时播放多个连接，声音会混合；每个接收器最多 32 个连接，实际并发还受音频设备和系统资源限制。停止接收或停止播放会中断当前连接。

**更新音色**：复制同名 WAV/TXT 到 `voice/` → `tts_refresh_voices` → 检查返回的 `skipped` → `tts_voices` 或健康状态中确认 → 使用实际名称调用。刷新不会自动改变当前默认音色。

## 常见问题

- `text 不能为空` / `pairing_code 不能为空`：填入非空字符串。
- `未知音色` 或 HTTP 400：调用 `tts_voices` 查实际名称；检查同名 TXT 是否非空且编码正确，然后刷新。
- `服务启动失败` / 超时：检查模型、端口和 `log/mcp-model.log`、`log/engine.log`；模型缺失时只使用不依赖模型的局域网功能。MCP 调用和其局域网状态见 `log/mcp.log`。
- 连接失败或配对码错误：检查接收端已启动、目标 IP、端口、配对码和防火墙；先 `lan_test`。不要把发送端的 `127.0.0.1` 当成对方 IP。
- 监听失败或端口被占用：确认控制面板和 MCP 没有同时在同一端口启动接收器；分别调整或停止其中一个。
- 启动麦克风后无声：检查 `lan_status` 错误信息、系统麦克风权限和 `lan_devices`；选有输入通道的设备，接收端选有输出通道的设备。
- JSON-RPC 并发已满：等待已有调用完成再重试；更换工具实现后重连客户端刷新工具列表。

真实两机的防火墙、设备、延迟和回声取决于现场环境；本指南中的调用格式不代表已在所有客户端和网络环境测试。
