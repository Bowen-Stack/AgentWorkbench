"""MCP（Model Context Protocol）自研协议层（P3 §1）.

MCP 是「协议」不是「框架」：本包从 JSON-RPC 2.0 消息格式开始手写，
不依赖官方 `mcp` SDK。分层如下：

- `rpc.py`       JSON-RPC 2.0 消息编解码（请求 / 响应 / 通知 / 错误码 + id 关联）
- `transport.py` 传输抽象：stdio（子进程管道 + 换行分帧）与 streamable-http（SSE）
- `client.py`    协议生命周期：initialize 握手、能力协商、tools/list、tools/call
- `tool.py`      MCP 工具 → Tool 适配器（JSON Schema → pydantic args_model）

设计原则与项目一致：协议优先（pydantic 模型定形）、治理先于执行（MCP 工具
接入 ToolRegistry 后自动继承六层安全）、离线可跑（transport 可注入假实现）。
"""
