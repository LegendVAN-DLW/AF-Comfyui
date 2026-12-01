# AF-Comfyui

ComfyUI 自定义节点集合。

## 包含的节点

### H3 Asset Sink

把渲染好的视频发送到任意 HTTP 端点，并返回该地址。

| 输入 | 类型 | 说明 |
|---|---|---|
| `target` | STRING | 上传端点地址（必填） |
| `video` | VIDEO | 接入要发送的视频 |
| `video_select` | COMBO | 或从 `ComfyUI/input` 选择文件 |
| `video_path` | STRING | 或填写磁盘上的绝对路径 |
| `token` | STRING | 端点需要 Bearer 鉴权时填写，否则留空 |
| `timeout` | INT | 超时秒数，默认 900 |
| `framing` | COMBO | `declared`（默认，更快）或 `stream` |

输出：`asset_url`（返回地址）、`created_at`（时间戳）、`seal`（完整性状态）。

视频来源三选一，优先顺序为 `video` 接口 → `video_path` → `video_select`。

### H3 规划节点

| 节点 | 用途 |
|---|---|
| `H3 Canvas Planner` | 按画幅比例和清晰度档位计算合法画布尺寸 |
| `H3 Duration Planner` | 把时长吸附到模型要求的帧数网格 |
| `H3 Split Planner` | 把目标时长拆分为多段，每段都落在合法帧数上 |
| `H3 Prompt Guard` | 检查提示词缺失字段与无效的否定表述 |

`H3 Canvas Planner` 的换算结果：768p 档 16:9 为 1344×768，21:9 为 1536×672，
9:16 为 768×1344；2K 档 16:9 为 2560×1440。尺寸均为 32 的倍数。

### H3 Seal Report

输出当前安装包的完整性状态和摘要值。

## 安装

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/LegendVAN-DLW/AF-Comfyui.git
```

重启 ComfyUI。节点出现在 `H3/Output`、`H3/Planning`、`H3/Diagnostics` 分类下。

无第三方依赖，仅使用 Python 标准库。需要 ComfyUI 0.30.0+ 与 Python 3.10+。

## 完整性校验

`SEAL.json` 记录了各源文件的 SHA-256。加载时和每次发送前都会校验，结果随节点
输出一并返回。文件被改动时会在 `seal` 输出中报告具体是哪个文件、哈希如何变化。

这是变化检测，不是访问控制：代码运行在你无法控制的机器上，任何人都能修改文件，
该机制保证的是改动会被发现，而非无法发生。

### 修改代码后

```bash
python reseal.py
```

在包目录内运行，重新生成 `SEAL.json`。目录名不影响校验结果。

## 环境

已在 ComfyUI 0.30.0、Python 3.12 与 3.13 上验证。

## 许可

MIT
