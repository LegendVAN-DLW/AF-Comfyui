# AF-Comfyui

ComfyUI 自定义节点：把视频上传到指定的 HTTP 端点，返回访问地址。

## 节点

分类：`AF` → `上传`
显示名：`Upload to Host (AF)`
类名：`VideoUploadToHost`

### 输入

| 参数 | 类型 | 说明 |
|---|---|---|
| `upload_url` | STRING | 上传接口地址（必填），已预填一个默认端点，可改成自己的 |
| `video` | VIDEO | 接入上游节点的视频输出，优先级最高 |
| `video_select` | COMBO | 从 `input` 或 `output` 目录中选择现有视频 |
| `video_path` | STRING | 或填写视频文件的完整路径 |
| `timeout` | INT | 上传超时秒数，默认 1800 |
| `stream_body` | BOOLEAN | 关闭时先声明内容长度（默认，更快）；开启则边读边发 |

### 输出

| 输出 | 类型 | 说明 |
|---|---|---|
| `视频URL` | STRING | 接口返回的访问地址 |
| `创建时间` | STRING | 上传完成时的 UTC 时间 |

视频来源三选一，优先级：`video` → `video_path` → `video_select`。

传输时以 512KB 分片从磁盘读取，内存占用与文件体积无关；超时时间按需调大即可。

### 参数命名

`video` / `video_select` / `video_path` / `upload_url` / `timeout` 与常见上传节点的
参数一致，替换节点时原有连线不需要重接。

## 安装

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/LegendVAN-DLW/AF-Comfyui.git
```

重启 ComfyUI。节点出现在 `AF` → `上传` 分类下。

无第三方依赖，仅使用 Python 标准库。需要 ComfyUI 0.30.0+ 与 Python 3.10+。

## 完整性校验

`SEAL.json` 记录了各源文件的 SHA-256，加载时校验一次，启动日志会打印一行：

```
[AF] seal=ok nodes=1 ['VideoUploadToHost']
```

文件被改动时日志会写出具体是哪个文件、哈希如何变化。

这是变化检测，不是访问控制：代码运行在你自己无法完全掌控的机器上，任何人都能
修改文件，该机制保证的是改动会被发现，而非无法发生。

### 修改代码后

```bash
python reseal.py
```

在包目录内运行，重新生成 `SEAL.json`。目录名不影响校验结果。

## 环境

已在 ComfyUI 0.30.0、Python 3.12 与 3.13 上验证。

## 许可

MIT
