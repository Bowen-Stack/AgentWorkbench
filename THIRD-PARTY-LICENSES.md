# Third-Party Licenses — AgentWorkbench

本仓库自身采用 MIT License（见 LICENSE）。

下表由 `ops/gen-third-party-licenses.py` 从本机
`.venv/Lib/site-packages/*.dist-info/METADATA` 实际读取汇总
（`License-Expression` / License Classifier / `License` 字段），按许可证类别分组。
**权威且带版本与哈希的清单**是 `.github/workflows/sbom.yml` 产出的可下载 SBOM artifact；
若此处与发行包内 `LICENSE` / `METADATA` 不一致，以发行包内文本为准。
本文件不构成法律意见。

共识别 91 个第三方发行包，17 类许可证声明。

## 3-Clause BSD License（1）

| 组件 | 版本 |
| --- | --- |
| `protobuf` | `7.36.2` |

## Apache Software License（4）

| 组件 | 版本 |
| --- | --- |
| `distro` | `1.9.0` |
| `requests` | `2.34.2` |
| `requests-toolbelt` | `1.0.0` |
| `sniffio` | `1.3.1` |

## Apache-2.0（15）

| 组件 | 版本 |
| --- | --- |
| `coverage` | `7.17.5` |
| `docker` | `7.2.0` |
| `googleapis-common-protos` | `1.76.0` |
| `openai` | `3.61.0` |
| `opentelemetry-api` | `1.45.2` |
| `opentelemetry-exporter-http-transport` | `0.66b2` |
| `opentelemetry-exporter-otlp-common` | `0.66b2` |
| `opentelemetry-exporter-otlp-proto-common` | `1.45.2` |
| `opentelemetry-exporter-otlp-proto-http` | `1.45.2` |
| `opentelemetry-proto` | `1.45.2` |
| `opentelemetry-sdk` | `1.45.2` |
| `opentelemetry-semantic-conventions` | `0.66b2` |
| `playwright` | `1.65.2` |
| `pytest-asyncio` | `1.5.0` |
| `tenacity` | `9.2.1` |

## Apache-2.0 OR BSD-2-Clause（1）

| 组件 | 版本 |
| --- | --- |
| `packaging` | `26.4` |

## Apache-2.0 OR MIT（1）

| 组件 | 版本 |
| --- | --- |
| `ormsgpack` | `1.13.1` |

## BSD License（5）

| 组件 | 版本 |
| --- | --- |
| `colorama` | `0.4.6` |
| `grimp` | `3.20` |
| `httpx` | `0.28.1` |
| `import-linter` | `2.17` |
| `respx` | `0.23.1` |

## BSD-2-Clause（2）

| 组件 | 版本 |
| --- | --- |
| `pygments` | `2.21.0` |
| `xxhash` | `4.1.0` |

## BSD-3-Clause（15）

| 组件 | 版本 |
| --- | --- |
| `click` | `8.5.1` |
| `httpcore` | `1.0.9` |
| `httpcore2` | `2.17.0` |
| `httpx2` | `2.17.0` |
| `idna` | `3.20` |
| `jsonpatch` | `1.49` |
| `jsonpointer` | `3.12` |
| `lxml` | `6.1.3` |
| `python-dotenv` | `1.2.4` |
| `sse-starlette` | `3.7.1` |
| `starlette` | `1.10.0` |
| `uuid-utils` | `0.20.0` |
| `uvicorn` | `0.54.0` |
| `websockets` | `17.4` |
| `zstandard` | `0.26.0` |

## ISC License (ISCL)（1）

| 组件 | 版本 |
| --- | --- |
| `shellingham` | `1.5.4` |

## MIT（28）

| 组件 | 版本 |
| --- | --- |
| `annotated-doc` | `0.0.7` |
| `annotated-types` | `0.8.0` |
| `anyio` | `4.16.0` |
| `ast-serialize` | `0.13.1` |
| `charset-normalizer` | `3.5.3` |
| `fastapi` | `0.165.0` |
| `iniconfig` | `2.3.1` |
| `jiter` | `0.19.0` |
| `langgraph` | `1.3.3` |
| `langgraph-checkpoint` | `4.4.0` |
| `langgraph-prebuilt` | `1.1.3` |
| `langgraph-sdk` | `0.4.17` |
| `langsmith` | `0.17.0` |
| `librt` | `0.17.0` |
| `mypy` | `2.4.1` |
| `mypy-extensions` | `1.2.0` |
| `pip` | `26.2.1` |
| `pydantic` | `2.14.4` |
| `pydantic-core` | `2.50.5` |
| `pydantic-settings` | `2.16.3` |
| `pytest` | `9.2.0` |
| `pytest-cov` | `7.1.0` |
| `ruff` | `0.17.6` |
| `soupsieve` | `4.1.3` |
| `truststore` | `0.10.5` |
| `typer` | `0.29.3` |
| `typing-inspection` | `0.4.5` |
| `urllib3` | `2.8.0` |

## MIT AND PSF-2.0（1）

| 组件 | 版本 |
| --- | --- |
| `greenlet` | `3.5.6` |

## MIT License（10）

| 组件 | 版本 |
| --- | --- |
| `aiosqlite` | `0.22.1` |
| `beautifulsoup4` | `4.15.0` |
| `h11` | `0.16.0` |
| `langchain-core` | `1.9.5` |
| `langchain-protocol` | `0.0.22` |
| `markdown-it-py` | `4.3.0` |
| `mdurl` | `0.1.2` |
| `pluggy` | `1.7.0` |
| `pyyaml` | `6.0.5` |
| `rich` | `15.0.0` |

## MIT OR Apache-2.0（2）

| 组件 | 版本 |
| --- | --- |
| `structlog` | `26.1.0` |
| `uv` | `0.13.10` |

## Mozilla Public License 2.0 (MPL 2.0)（2）

| 组件 | 版本 |
| --- | --- |
| `certifi` | `2026.11.20` |
| `pathspec` | `1.1.1` |

## MPL-2.0 AND (Apache-2.0 OR MIT)（1）

| 组件 | 版本 |
| --- | --- |
| `meteorjson` | `3.13.0` |

## PSF-2.0（1）

| 组件 | 版本 |
| --- | --- |
| `typing-extensions` | `4.16.0` |

## Python Software Foundation License（1）

| 组件 | 版本 |
| --- | --- |
| `pywin32` | `312` |
