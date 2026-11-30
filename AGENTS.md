# 项目维护约定

- 面向使用者的入门和配置说明写在 `README.md`，MCP 工具参数、返回值和调用流程见 `MCP使用指南.md`；增删工具或更改配置、行为时同步核对并更新文档。
- 此目录是可复制的便携软件；路径应从程序目录推导，避免写死本机安装路径。不要修改或删除用户模型、音色、输出、日志和通讯配置，除非用户明确要求。
- `app/mcp_server.py` 使用 stdio；标准输出只允许写 JSON-RPC。诊断信息写 stderr。修改工具后验证 `tools/list` 和调用，并说明客户端需重新连接。
- TTS 与局域网接收独立：无模型时局域网功能仍应工作。不要在 UI 或 MCP 启动时强制加载模型。
- 在项目根目录运行 `$env:PYTHONPATH="$PWD\app"; $env:PYTHONUTF8='1'; .\python\python.exe -m unittest discover -s tests -v`。涉及本机回环的测试可能受沙箱网络限制。
