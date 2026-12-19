# Third-Party Licenses — AgentWorkbench

本仓库自身采用 MIT License（见 LICENSE）。

本清单由 `ops/gen-third-party-licenses.py` 生成：

```bash
python ops/gen-third-party-licenses.py                    # 默认读取 .venv/Lib/site-packages
python ops/gen-third-party-licenses.py --site-packages <site-packages 路径>
```

- Python 部分从 site-packages 的 `*.dist-info/METADATA` 实际读取 `License-Expression` /
  License Classifier / `License` 字段，按许可证类别分组；
- 前端部分从 `frontend/package-lock.json` 的 `packages[*].license` 字段读取，按许可证类别分组。

**权威且带版本与哈希的清单**是 `.github/workflows/sbom.yml` 产出的可下载 SBOM artifact；
若此处与发行包内 `LICENSE` / `METADATA` 不一致，以发行包内文本为准。
本文件不构成法律意见。

共识别 91 个 Python 第三方发行包（17 类许可证声明）、449 个前端 npm 包（13 类许可证声明）。

## Python 依赖

### 3-Clause BSD License（1）

| 组件 | 版本 |
| --- | --- |
| `protobuf` | `7.36.2` |

### Apache Software License（4）

| 组件 | 版本 |
| --- | --- |
| `distro` | `1.9.0` |
| `requests` | `2.34.2` |
| `requests-toolbelt` | `1.0.0` |
| `sniffio` | `1.3.1` |

### Apache-2.0（15）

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

### Apache-2.0 OR BSD-2-Clause（1）

| 组件 | 版本 |
| --- | --- |
| `packaging` | `26.4` |

### Apache-2.0 OR MIT（1）

| 组件 | 版本 |
| --- | --- |
| `ormsgpack` | `1.13.1` |

### BSD License（5）

| 组件 | 版本 |
| --- | --- |
| `colorama` | `0.4.6` |
| `grimp` | `3.20` |
| `httpx` | `0.28.1` |
| `import-linter` | `2.17` |
| `respx` | `0.23.1` |

### BSD-2-Clause（2）

| 组件 | 版本 |
| --- | --- |
| `pygments` | `2.21.0` |
| `xxhash` | `4.1.0` |

### BSD-3-Clause（15）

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

### ISC License (ISCL)（1）

| 组件 | 版本 |
| --- | --- |
| `shellingham` | `1.5.4` |

### MIT（28）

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

### MIT AND PSF-2.0（1）

| 组件 | 版本 |
| --- | --- |
| `greenlet` | `3.5.6` |

### MIT License（10）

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

### MIT OR Apache-2.0（2）

| 组件 | 版本 |
| --- | --- |
| `structlog` | `26.1.0` |
| `uv` | `0.13.10` |

### Mozilla Public License 2.0 (MPL 2.0)（2）

| 组件 | 版本 |
| --- | --- |
| `certifi` | `2026.11.20` |
| `pathspec` | `1.1.1` |

### MPL-2.0 AND (Apache-2.0 OR MIT)（1）

| 组件 | 版本 |
| --- | --- |
| `meteorjson` | `3.13.0` |

### PSF-2.0（1）

| 组件 | 版本 |
| --- | --- |
| `typing-extensions` | `4.16.0` |

### Python Software Foundation License（1）

| 组件 | 版本 |
| --- | --- |
| `pywin32` | `312` |

## 前端依赖（npm）

### (MIT OR CC0-1.0)（1）

| 组件 | 版本 |
| --- | --- |
| `type-fest` | `4.41.0` |

### 0BSD（2）

| 组件 | 版本 |
| --- | --- |
| `tslib` | `2.8.1` |
| `tslib` | `2.9.1` |

### Apache-2.0（22）

| 组件 | 版本 |
| --- | --- |
| `@eslint/config-array` | `0.23.6` |
| `@eslint/config-helpers` | `0.7.0` |
| `@eslint/core` | `1.2.1` |
| `@eslint/object-schema` | `3.0.5` |
| `@eslint/plugin-kit` | `0.7.3` |
| `@humanfs/core` | `0.19.2` |
| `@humanfs/node` | `0.16.8` |
| `@humanfs/types` | `0.15.0` |
| `@humanwhocodes/module-importer` | `1.0.1` |
| `@humanwhocodes/retry` | `0.4.3` |
| `@playwright/test` | `1.65.1` |
| `aria-query` | `5.3.0` |
| `baseline-browser-mapping` | `2.11.39` |
| `detect-libc` | `2.1.2` |
| `eslint-visitor-keys` | `3.4.3` |
| `eslint-visitor-keys` | `5.0.1` |
| `expect-type` | `1.4.0` |
| `playwright` | `1.65.1` |
| `playwright-core` | `1.65.1` |
| `typescript` | `5.9.3` |
| `xml-name-validator` | `5.0.0` |
| `yaml-ast-parser` | `0.0.43` |

### BlueOak-1.0.0（4）

| 组件 | 版本 |
| --- | --- |
| `@isaacs/nonrecursive-glob-match` | `1.1.9` |
| `graceful-fs` | `4.2.12` |
| `lru-cache` | `11.5.3` |
| `minimatch` | `11.0.18` |

### BSD-2-Clause（8）

| 组件 | 版本 |
| --- | --- |
| `entities` | `9.0.0` |
| `eslint-scope` | `9.1.2` |
| `espree` | `11.2.0` |
| `esrecurse` | `4.3.0` |
| `estraverse` | `5.3.0` |
| `esutils` | `2.0.3` |
| `uri-js` | `4.4.1` |
| `webidl-conversions` | `8.0.1` |

### BSD-3-Clause（4）

| 组件 | 版本 |
| --- | --- |
| `d3-ease` | `3.0.2` |
| `esquery` | `1.7.0` |
| `source-map-js` | `1.3.0` |
| `tough-cookie` | `6.1.0` |

### CC-BY-4.0（1）

| 组件 | 版本 |
| --- | --- |
| `caniuse-lite` | `1.0.30001828` |

### ISC（25）

| 组件 | 版本 |
| --- | --- |
| `@ungap/structured-clone` | `1.4.0` |
| `d3-array` | `3.2.5` |
| `d3-color` | `3.1.1` |
| `d3-format` | `3.1.3` |
| `d3-interpolate` | `3.0.2` |
| `d3-path` | `3.1.1` |
| `d3-scale` | `4.0.3` |
| `d3-shape` | `3.2.1` |
| `d3-time` | `3.1.1` |
| `d3-time-format` | `4.1.1` |
| `d3-timer` | `3.0.2` |
| `electron-to-chromium` | `1.5.494` |
| `flatted` | `3.4.4` |
| `glob-parent` | `6.0.2` |
| `internmap` | `2.0.3` |
| `isexe` | `2.0.0` |
| `lru-cache` | `5.1.1` |
| `minimatch` | `5.1.9` |
| `picocolors` | `1.1.1` |
| `saxes` | `6.0.0` |
| `semver` | `6.3.2` |
| `semver` | `7.8.6` |
| `which` | `2.0.2` |
| `yallist` | `3.1.1` |
| `yargs-parser` | `21.1.1` |

### MIT（361）

| 组件 | 版本 |
| --- | --- |
| `@adobe/css-tools` | `4.5.0` |
| `@alloc/quick-lru` | `5.3.0` |
| `@babel/code-frame` | `7.29.7` |
| `@babel/compat-data` | `7.29.7` |
| `@babel/core` | `7.29.13` |
| `@babel/generator` | `7.29.15` |
| `@babel/helper-compilation-targets` | `7.29.13` |
| `@babel/helper-globals` | `7.29.7` |
| `@babel/helper-module-imports` | `7.29.7` |
| `@babel/helper-module-transforms` | `7.29.14` |
| `@babel/helper-string-parser` | `7.29.15` |
| `@babel/helper-validator-identifier` | `7.29.7` |
| `@babel/helper-validator-option` | `7.29.7` |
| `@babel/helpers` | `7.29.15` |
| `@babel/parser` | `7.29.15` |
| `@babel/runtime` | `7.29.15` |
| `@babel/template` | `7.29.7` |
| `@babel/traverse` | `7.29.15` |
| `@babel/types` | `7.29.15` |
| `@bcoe/v8-coverage` | `1.0.2` |
| `@cacheable/memory` | `2.2.0` |
| `@cacheable/utils` | `2.5.0` |
| `@emnapi/core` | `1.11.3` |
| `@emnapi/runtime` | `1.11.3` |
| `@emnapi/wasi-threads` | `1.2.3` |
| `@eslint-community/eslint-utils` | `4.10.1` |
| `@eslint-community/regexpp` | `4.12.3` |
| `@eslint/js` | `10.0.1` |
| `@exodus/bytes` | `1.16.0` |
| `@jridgewell/gen-mapping` | `0.3.13` |
| `@jridgewell/remapping` | `2.3.5` |
| `@jridgewell/resolve-uri` | `3.1.3` |
| `@jridgewell/sourcemap-codec` | `1.6.0` |
| `@jridgewell/trace-mapping` | `0.3.31` |
| `@keyv/bigmap` | `1.3.1` |
| `@keyv/serialize` | `1.1.1` |
| `@napi-rs/wasm-runtime` | `1.2.2` |
| `@oxc-project/types` | `0.162.0` |
| `@redocly/ajv` | `8.11.2` |
| `@redocly/config` | `0.22.0` |
| `@redocly/openapi-core` | `1.34.24` |
| `@reduxjs/toolkit` | `2.15.0` |
| `@rolldown/binding-android-arm-eabi` | `1.5.0` |
| `@rolldown/binding-android-arm64` | `1.5.0` |
| `@rolldown/binding-darwin-arm64` | `1.5.0` |
| `@rolldown/binding-darwin-x64` | `1.5.0` |
| `@rolldown/binding-freebsd-x64` | `1.5.0` |
| `@rolldown/binding-linux-arm-gnueabihf` | `1.5.0` |
| `@rolldown/binding-linux-arm64-gnu` | `1.5.0` |
| `@rolldown/binding-linux-arm64-musl` | `1.5.0` |
| `@rolldown/binding-linux-ppc64-gnu` | `1.5.0` |
| `@rolldown/binding-linux-s390x-gnu` | `1.5.0` |
| `@rolldown/binding-linux-x64-gnu` | `1.5.0` |
| `@rolldown/binding-linux-x64-musl` | `1.5.0` |
| `@rolldown/binding-openharmony-arm64` | `1.5.0` |
| `@rolldown/binding-wasm32-wasi` | `1.5.0` |
| `@rolldown/binding-win32-arm64-msvc` | `1.5.0` |
| `@rolldown/binding-win32-x64-msvc` | `1.5.0` |
| `@rolldown/pluginutils` | `1.1.1` |
| `@standard-schema/spec` | `1.1.0` |
| `@standard-schema/utils` | `0.3.0` |
| `@tailwindcss/node` | `4.3.5` |
| `@tailwindcss/oxide` | `4.3.5` |
| `@tailwindcss/oxide-android-arm64` | `4.3.5` |
| `@tailwindcss/oxide-darwin-arm64` | `4.3.5` |
| `@tailwindcss/oxide-darwin-x64` | `4.3.5` |
| `@tailwindcss/oxide-freebsd-x64` | `4.3.5` |
| `@tailwindcss/oxide-linux-arm-gnueabihf` | `4.3.5` |
| `@tailwindcss/oxide-linux-arm64-gnu` | `4.3.5` |
| `@tailwindcss/oxide-linux-arm64-musl` | `4.3.5` |
| `@tailwindcss/oxide-linux-x64-gnu` | `4.3.5` |
| `@tailwindcss/oxide-linux-x64-musl` | `4.3.5` |
| `@tailwindcss/oxide-wasm32-wasi` | `4.3.5` |
| `@tailwindcss/oxide-win32-arm64-msvc` | `4.3.5` |
| `@tailwindcss/oxide-win32-x64-msvc` | `4.3.5` |
| `@tailwindcss/postcss` | `4.3.5` |
| `@tanstack/query-core` | `5.108.4` |
| `@tanstack/react-query` | `5.108.4` |
| `@testing-library/dom` | `10.4.2` |
| `@testing-library/jest-dom` | `8.0.0` |
| `@testing-library/react` | `16.3.3` |
| `@tybys/wasm-util` | `0.10.3` |
| `@types/aria-query` | `5.0.4` |
| `@types/chai` | `5.2.3` |
| `@types/d3-array` | `3.2.2` |
| `@types/d3-color` | `3.1.3` |
| `@types/d3-ease` | `3.0.2` |
| `@types/d3-interpolate` | `3.0.4` |
| `@types/d3-path` | `3.1.1` |
| `@types/d3-scale` | `4.0.9` |
| `@types/d3-shape` | `3.2.0` |
| `@types/d3-time` | `3.0.4` |
| `@types/d3-timer` | `3.0.2` |
| `@types/debug` | `4.1.13` |
| `@types/deep-eql` | `4.0.2` |
| `@types/esrecurse` | `4.3.1` |
| `@types/estree` | `1.0.11` |
| `@types/estree-jsx` | `1.0.5` |
| `@types/hast` | `3.0.5` |
| `@types/json-schema` | `7.0.15` |
| `@types/mdast` | `4.0.4` |
| `@types/ms` | `2.1.0` |
| `@types/prop-types` | `15.7.15` |
| `@types/react` | `18.3.32` |
| `@types/react-dom` | `18.3.7` |
| `@types/unist` | `2.0.11` |
| `@types/unist` | `3.0.3` |
| `@types/use-sync-external-store` | `0.0.6` |
| `@typescript-eslint/eslint-plugin` | `8.74.0` |
| `@typescript-eslint/parser` | `8.74.0` |
| `@typescript-eslint/project-service` | `8.74.0` |
| `@typescript-eslint/scope-manager` | `8.74.0` |
| `@typescript-eslint/tsconfig-utils` | `8.74.0` |
| `@typescript-eslint/type-utils` | `8.74.0` |
| `@typescript-eslint/types` | `8.74.0` |
| `@typescript-eslint/typescript-estree` | `8.74.0` |
| `@typescript-eslint/utils` | `8.74.0` |
| `@typescript-eslint/visitor-keys` | `8.74.0` |
| `@vitejs/plugin-react` | `6.3.0` |
| `@vitest/coverage-v8` | `5.1.2` |
| `@vitest/istanbul-lib-coverage` | `2.1.1` |
| `@vitest/istanbul-lib-report` | `2.1.1` |
| `@vitest/mocker` | `5.1.2` |
| `@vitest/spy` | `5.1.2` |
| `acorn` | `8.19.0` |
| `acorn-jsx` | `5.3.2` |
| `agent-base` | `7.1.4` |
| `ajv` | `6.15.0` |
| `ansi-colors` | `4.1.3` |
| `ansi-regex` | `5.0.1` |
| `ansi-styles` | `5.2.0` |
| `assertion-error` | `2.0.1` |
| `ast-v8-to-istanbul` | `1.0.8` |
| `autoprefixer` | `10.7.0` |
| `bail` | `2.0.2` |
| `balanced-match` | `1.0.2` |
| `balanced-match` | `4.0.4` |
| `bcp-47` | `2.1.2` |
| `bcp-47-match` | `2.0.3` |
| `brace-expansion` | `2.1.8` |
| `brace-expansion` | `5.1.0` |
| `browserslist` | `4.29.6` |
| `cacheable` | `2.5.0` |
| `ccount` | `2.0.1` |
| `chai` | `6.3.0` |
| `change-case` | `5.4.4` |
| `character-entities` | `2.0.2` |
| `character-entities-html4` | `2.1.0` |
| `character-entities-legacy` | `3.0.0` |
| `character-reference-invalid` | `2.0.1` |
| `colorette` | `1.4.0` |
| `comma-separated-tokens` | `2.0.3` |
| `convert-source-map` | `2.0.0` |
| `cookie` | `1.1.1` |
| `cross-spawn` | `7.1.2` |
| `css.escape` | `1.5.1` |
| `csstype` | `3.2.4` |
| `data-urls` | `8.0.0` |
| `debug` | `4.4.3` |
| `decimal.js` | `10.6.0` |
| `decimal.js-light` | `2.5.1` |
| `decode-named-character-reference` | `1.3.0` |
| `deep-is` | `0.1.4` |
| `dequal` | `2.0.3` |
| `devlop` | `1.1.0` |
| `dom-accessibility-api` | `0.5.16` |
| `dom-accessibility-api` | `0.6.3` |
| `enhanced-resolve` | `5.27.1` |
| `es-module-lexer` | `2.3.2` |
| `es-toolkit` | `1.53.2` |
| `escalade` | `3.2.0` |
| `escape-string-regexp` | `4.0.0` |
| `eslint` | `10.15.0` |
| `eslint-plugin-react-hooks` | `7.1.1` |
| `eslint-plugin-react-refresh` | `0.5.8` |
| `estree-util-is-identifier-name` | `3.0.0` |
| `estree-walker` | `3.0.3` |
| `eventemitter3` | `5.0.4` |
| `extend` | `3.0.2` |
| `fast-deep-equal` | `3.1.3` |
| `fast-json-stable-stringify` | `2.1.0` |
| `fast-levenshtein` | `2.0.6` |
| `fdir` | `6.5.0` |
| `file-entry-cache` | `11.1.5` |
| `find-up` | `5.0.0` |
| `flat-cache` | `6.1.23` |
| `fraction.js` | `5.3.4` |
| `framer-motion` | `14.14.0` |
| `fsevents` | `2.3.3` |
| `gensync` | `1.0.0-beta.2` |
| `globals` | `17.14.0` |
| `hashery` | `1.5.1` |
| `hast-util-to-jsx-runtime` | `2.3.7` |
| `hast-util-whitespace` | `3.0.0` |
| `hermes-estree` | `0.25.1` |
| `hermes-parser` | `0.25.1` |
| `hookified` | `1.15.1` |
| `hookified` | `2.2.0` |
| `html-encoding-sniffer` | `7.0.0` |
| `html-url-attributes` | `3.0.1` |
| `https-proxy-agent` | `7.0.6` |
| `ignore` | `5.3.2` |
| `ignore` | `7.0.17` |
| `immer` | `11.2.10` |
| `imurmurhash` | `0.1.4` |
| `indent-string` | `4.0.0` |
| `index-to-position` | `1.2.0` |
| `inline-style-parser` | `0.2.9` |
| `is-alphabetical` | `2.0.1` |
| `is-alphanumerical` | `2.0.1` |
| `is-decimal` | `2.0.1` |
| `is-extglob` | `2.1.1` |
| `is-glob` | `4.0.3` |
| `is-hexadecimal` | `2.0.1` |
| `is-plain-obj` | `4.1.0` |
| `is-potential-custom-element-name` | `1.0.1` |
| `jiti` | `2.7.0` |
| `js-levenshtein` | `1.1.6` |
| `js-tokens` | `10.0.1` |
| `js-tokens` | `4.0.0` |
| `js-yaml` | `4.3.2` |
| `jsdom` | `31.0.1` |
| `jsesc` | `3.1.0` |
| `json-schema-traverse` | `0.4.1` |
| `json-schema-traverse` | `1.0.0` |
| `json-stable-stringify-without-jsonify` | `1.0.1` |
| `json5` | `2.2.3` |
| `keyv` | `5.6.0` |
| `levn` | `0.4.1` |
| `locate-path` | `6.0.0` |
| `longest-streak` | `3.1.0` |
| `loose-envify` | `1.4.0` |
| `lz-string` | `1.5.0` |
| `magic-string` | `1.4.5` |
| `magicast` | `0.5.5` |
| `mdast-util-from-markdown` | `2.1.0` |
| `mdast-util-mdx-expression` | `2.0.1` |
| `mdast-util-mdx-jsx` | `3.2.2` |
| `mdast-util-mdxjs-esm` | `2.0.1` |
| `mdast-util-phrasing` | `4.1.0` |
| `mdast-util-to-hast` | `13.2.2` |
| `mdast-util-to-markdown` | `2.2.4` |
| `mdast-util-to-string` | `4.0.0` |
| `micromark` | `4.0.3` |
| `micromark-core-commonmark` | `2.0.4` |
| `micromark-factory-destination` | `2.0.1` |
| `micromark-factory-label` | `2.0.1` |
| `micromark-factory-space` | `2.1.0` |
| `micromark-factory-title` | `2.0.1` |
| `micromark-factory-whitespace` | `2.0.1` |
| `micromark-util-character` | `2.1.1` |
| `micromark-util-chunked` | `2.0.1` |
| `micromark-util-classify-character` | `2.0.1` |
| `micromark-util-combine-extensions` | `2.0.1` |
| `micromark-util-decode-numeric-character-reference` | `2.0.2` |
| `micromark-util-decode-string` | `2.0.1` |
| `micromark-util-edit-map` | `1.0.0` |
| `micromark-util-encode` | `2.0.1` |
| `micromark-util-html-tag-name` | `2.0.1` |
| `micromark-util-normalize-identifier` | `2.0.1` |
| `micromark-util-resolve-all` | `2.0.1` |
| `micromark-util-sanitize-uri` | `2.0.1` |
| `micromark-util-subtokenize` | `2.1.0` |
| `micromark-util-symbol` | `2.0.1` |
| `micromark-util-types` | `2.0.3` |
| `min-indent` | `1.0.1` |
| `motion-dom` | `14.14.0` |
| `motion-utils` | `14.7.0` |
| `ms` | `2.1.3` |
| `nanoid` | `3.3.20` |
| `napi-windows-process-start-time` | `0.1.0` |
| `natural-compare` | `1.4.0` |
| `node-releases` | `2.0.65` |
| `obug` | `3.0.0` |
| `openapi-typescript` | `7.13.0` |
| `optionator` | `0.9.4` |
| `p-limit` | `3.1.0` |
| `p-locate` | `5.0.0` |
| `parse-entities` | `4.0.2` |
| `parse-json` | `8.3.0` |
| `parse5` | `8.1.1` |
| `parse5-parser-stream` | `8.1.1` |
| `path-exists` | `4.0.0` |
| `path-key` | `3.1.1` |
| `picomatch` | `4.0.7` |
| `pluralize` | `8.0.0` |
| `postcss` | `8.5.35` |
| `postcss-value-parser` | `4.2.0` |
| `prelude-ls` | `1.2.1` |
| `prettier` | `3.10.1` |
| `pretty-format` | `27.5.1` |
| `property-information` | `7.2.0` |
| `punycode` | `2.3.1` |
| `qified` | `0.10.1` |
| `react` | `18.3.1` |
| `react-dom` | `18.3.1` |
| `react-is` | `17.0.2` |
| `react-is` | `18.3.1` |
| `react-markdown` | `10.1.0` |
| `react-redux` | `9.3.1` |
| `react-router` | `7.18.7` |
| `react-router-dom` | `7.18.7` |
| `recharts` | `3.11.3` |
| `redent` | `3.0.0` |
| `redux` | `5.0.1` |
| `redux-thunk` | `3.1.0` |
| `remark-parse` | `11.0.0` |
| `remark-rehype` | `11.1.2` |
| `require-from-string` | `2.0.2` |
| `reselect` | `5.2.0` |
| `rolldown` | `1.5.0` |
| `scheduler` | `0.23.2` |
| `set-cookie-parser` | `2.7.3` |
| `shebang-command` | `2.0.0` |
| `shebang-regex` | `3.0.0` |
| `space-separated-tokens` | `2.0.2` |
| `std-env` | `4.3.0` |
| `stringify-entities` | `4.0.5` |
| `strip-indent` | `3.0.0` |
| `style-to-object` | `2.0.2` |
| `supports-color` | `10.2.2` |
| `tailwindcss` | `4.3.5` |
| `tapable` | `2.3.4` |
| `tiny-invariant` | `1.3.3` |
| `tinybench` | `6.2.5` |
| `tinyexec` | `1.4.0` |
| `tinyglobby` | `0.2.17` |
| `tinyrainbow` | `3.2.0` |
| `tldts` | `7.6.0` |
| `tldts-core` | `7.6.0` |
| `tr46` | `7.0.0` |
| `trim-lines` | `3.0.1` |
| `trough` | `2.2.0` |
| `ts-api-utils` | `2.5.0` |
| `type-check` | `0.4.0` |
| `typescript-eslint` | `8.74.0` |
| `undici` | `8.13.1` |
| `unified` | `11.0.5` |
| `unist-util-is` | `6.0.1` |
| `unist-util-position` | `5.0.0` |
| `unist-util-stringify-position` | `4.0.0` |
| `unist-util-visit` | `5.2.0` |
| `unist-util-visit-parents` | `6.1.0` |
| `update-browserslist-db` | `1.4.0` |
| `uri-js-replace` | `1.0.3` |
| `use-sync-external-store` | `1.7.0` |
| `vfile` | `6.0.3` |
| `vfile-message` | `4.0.4` |
| `vite` | `8.4.4` |
| `vitest` | `5.1.2` |
| `w3c-xmlserializer` | `6.0.0` |
| `whatwg-mimetype` | `5.0.0` |
| `whatwg-url` | `17.3.0` |
| `why-is-node-running` | `3.2.1` |
| `word-wrap` | `1.2.5` |
| `xmlchars` | `2.2.0` |
| `yocto-queue` | `0.1.0` |
| `zod` | `4.6.7` |
| `zod-validation-error` | `4.0.2` |
| `zustand` | `5.1.0` |
| `zwitch` | `2.0.4` |

### MIT AND ISC AND BSD-3-Clause（1）

| 组件 | 版本 |
| --- | --- |
| `victory-vendor` | `38.2.0` |

### MPL-2.0（14）

| 组件 | 版本 |
| --- | --- |
| `@axe-core/playwright` | `4.14.1` |
| `axe-core` | `4.14.1` |
| `lightningcss` | `1.33.0` |
| `lightningcss-android-arm64` | `1.33.0` |
| `lightningcss-darwin-arm64` | `1.33.0` |
| `lightningcss-darwin-x64` | `1.33.0` |
| `lightningcss-freebsd-x64` | `1.33.0` |
| `lightningcss-linux-arm-gnueabihf` | `1.33.0` |
| `lightningcss-linux-arm64-gnu` | `1.33.0` |
| `lightningcss-linux-arm64-musl` | `1.33.0` |
| `lightningcss-linux-x64-gnu` | `1.33.0` |
| `lightningcss-linux-x64-musl` | `1.33.0` |
| `lightningcss-win32-arm64-msvc` | `1.33.0` |
| `lightningcss-win32-x64-msvc` | `1.33.0` |

### OFL-1.1（5）

| 组件 | 版本 |
| --- | --- |
| `@fontsource/inter` | `5.3.0` |
| `@fontsource/jetbrains-mono` | `5.3.0` |
| `@fontsource/overpass` | `5.3.0` |
| `@fontsource/overpass-mono` | `5.3.0` |
| `@fontsource/space-grotesk` | `5.3.0` |

### Python-2.0（1）

| 组件 | 版本 |
| --- | --- |
| `argparse` | `2.0.1` |
