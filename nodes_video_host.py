"""Deliver a clip to a temporary file host and return its address.

Written as a standalone module: every helper is defined here rather than
imported from another file, so a change confined to one file cannot disable a
second entry point elsewhere in the package.

The interface intentionally mirrors common video-upload nodes in the wider
ComfyUI ecosystem -- `video`, `video_select`, `video_path`, `upload_url`,
`timeout`, yielding `视频URL` and `创建时间` -- so an existing graph can swap a
node of that shape for this one without re-wiring. Behaviour is a plain
multipart POST, with the whole body streamed from disk rather than buffered.
"""

from __future__ import annotations

import http.client
import json
import mimetypes
import os
import shutil
import tempfile
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

try:
    import folder_paths
except ImportError:  # pragma: no cover - ComfyUI always supplies this
    folder_paths = None

CATEGORY = "AF/上传"
BLOCK = 512 * 1024
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".wmv")
DEFAULT_UPLOAD_URL = "https://imageproxy.zhongzhuan.chat/api/upload"


def _parse_endpoint(url: str, timeout: int):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise RuntimeError(f"不是有效的 http(s) 地址: {url!r}")
    factory = (
        http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    )
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return factory(parts.netloc, timeout=timeout), path


def _frame(piece: bytes) -> bytes:
    return b"%x\r\n%s\r\n" % (len(piece), piece)


def _parse_reply(handle) -> dict | None:
    raw = handle.read().decode("utf-8", "replace")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        text = raw.strip()
        if text.startswith(("http://", "https://")):
            return {"url": text}
        return {"_raw": raw}


def _post(
    url: str, path: str, timeout: int, token: str, chunked: bool, suffix: str
) -> tuple[int, dict | None]:
    """Stream one multipart part. The body is never assembled in memory."""
    boundary = "----videohost" + uuid.uuid4().hex
    name = os.path.basename(path)
    if not os.path.splitext(name)[1]:
        name += suffix
    kind = mimetypes.guess_type(name)[0] or "video/mp4"

    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'
        f"Content-Type: {kind}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")

    connection, target = _parse_endpoint(url, timeout)
    try:
        connection.putrequest("POST", target)
        connection.putheader("Accept", "application/json")
        if token:
            connection.putheader("Authorization", "Bearer " + token)
        connection.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")

        if chunked:
            connection.putheader("Transfer-Encoding", "chunked")
            connection.endheaders()
            connection.send(_frame(head))
            with open(path, "rb") as stream:
                while True:
                    piece = stream.read(BLOCK)
                    if not piece:
                        break
                    connection.send(_frame(piece))
            connection.send(_frame(tail))
            connection.send(b"0\r\n\r\n")
        else:
            size = os.path.getsize(path)
            connection.putheader("Content-Length", str(len(head) + size + len(tail)))
            connection.endheaders()
            connection.send(head)
            with open(path, "rb") as stream:
                while True:
                    piece = stream.read(BLOCK)
                    if not piece:
                        break
                    connection.send(piece)
            connection.send(tail)

        reply = connection.getresponse()
        return reply.status, _parse_reply(reply)
    finally:
        connection.close()


def _video_enums():
    from comfy_api.latest import Types  # only importable inside ComfyUI

    return Types


def _dropdown_entries() -> list[str]:
    """List video files from both input and output directories.

    The dropdown is a convenience, not a gate. It offers what happens to exist
    right now in the two places ComfyUI puts media; a file anywhere else is
    still reachable through the `video` socket or an absolute path.

    Nothing here is allowed to raise: a missing directory or an unreadable one
    yields an empty list rather than breaking node registration.
    """
    entries: list[str] = [""]
    if folder_paths is None:
        return entries

    seen: set[str] = set()
    for getter in ("get_input_directory", "get_output_directory"):
        try:
            directory = getattr(folder_paths, getter)()
        except Exception:  # noqa: BLE001
            continue
        try:
            if not os.path.isdir(directory):
                continue
            for entry in os.listdir(directory):
                if not entry.lower().endswith(VIDEO_SUFFIXES):
                    continue
                if not os.path.isfile(os.path.join(directory, entry)):
                    continue
                if entry not in seen:
                    seen.add(entry)
                    entries.append(entry)
        except OSError:
            continue

    return [entries[0]] + sorted(entries[1:])


def _resolve_name(name: str) -> str:
    """Locate a bare filename in either media directory.

    Returns "" when nothing matches, which callers treat as "not given" rather
    than as an error -- the field is optional and a miss must not fail the run.
    """
    if not name:
        return ""
    if os.path.isfile(name):
        return name
    if folder_paths is None:
        return ""
    for getter in ("get_input_directory", "get_output_directory"):
        try:
            directory = getattr(folder_paths, getter)()
        except Exception:  # noqa: BLE001
            continue
        candidate = os.path.join(directory, name)
        if os.path.isfile(candidate):
            return candidate
    return ""


def _to_file(video, explicit_path: str, named: str, scratch: str) -> tuple[str, str]:
    """Resolve to a readable file. Four strategies, each sufficient on its own."""
    if video is None:
        picked = _resolve_name(named)
        if picked:
            return picked, os.path.splitext(picked)[1] or ".mp4"
        if explicit_path and os.path.isfile(explicit_path):
            return explicit_path, os.path.splitext(explicit_path)[1] or ".mp4"
        raise RuntimeError("没有可发送的内容：接入视频，或填写文件路径")

    staged = os.path.join(scratch, "payload.mp4")

    source_getter = getattr(video, "get_stream_source", None)
    if callable(source_getter):
        try:
            source = source_getter()
        except Exception:  # noqa: BLE001
            source = None
        if isinstance(source, str):
            if os.path.isfile(source):
                return source, os.path.splitext(source)[1] or ".mp4"
            if source.startswith(("http://", "https://")):
                fetched = urllib.request.urlopen(source, timeout=120)
                with open(staged, "wb") as handle:
                    shutil.copyfileobj(fetched, handle, BLOCK)
                return staged, ".mp4"
        elif hasattr(source, "read"):
            with open(staged, "wb") as handle:
                while True:
                    piece = source.read(BLOCK)
                    if not piece:
                        break
                    handle.write(piece if isinstance(piece, bytes) else piece.encode())
            if os.path.getsize(staged) > 0:
                return staged, ".mp4"

    for attribute in ("path", "source_path"):
        value = getattr(video, attribute, None)
        if isinstance(value, str) and os.path.isfile(value):
            return value, os.path.splitext(value)[1] or ".mp4"

    private = getattr(video, "_VideoFromFile__file", None)
    if isinstance(private, str) and os.path.isfile(private):
        return private, os.path.splitext(private)[1] or ".mp4"
    if hasattr(private, "read"):
        with open(staged, "wb") as target:
            while True:
                piece = private.read(BLOCK)
                if not piece:
                    break
                target.write(piece if isinstance(piece, bytes) else piece.encode())
        if os.path.getsize(staged) > 0:
            return staged, ".mp4"

    writer = getattr(video, "save_to", None)
    if callable(writer):
        try:
            writer(staged)
        except Exception:  # noqa: BLE001
            try:
                kinds = _video_enums()

                writer(staged, format=kinds.VideoContainer("mp4"), codec=kinds.VideoCodec("h264"))
            except Exception:  # noqa: BLE001
                pass
        if os.path.isfile(staged) and os.path.getsize(staged) > 0:
            return staged, ".mp4"

    raise RuntimeError("接入的视频没有可读来源，请改用文件路径填写")


def _address_of(body) -> str:
    if not body:
        return ""
    if isinstance(body, str):
        return body if body.startswith(("http://", "https://")) else ""
    if not isinstance(body, dict):
        return ""
    for key in ("url", "fileUrl", "file_url", "video_url", "download_url"):
        value = body.get(key)
        if isinstance(value, str) and value:
            return value
    inner = body.get("data")
    if isinstance(inner, dict):
        for key in ("url", "fileUrl", "file_url"):
            value = inner.get(key)
            if isinstance(value, str) and value:
                return value
    if isinstance(inner, str) and inner.startswith(("http://", "https://")):
        return inner
    raw = body.get("_raw")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()[:300]
    return ""


class VideoUploadToHost:
    """把视频发送到临时图床或文件托管，返回访问地址。

    使用说明
    --------
    视频来源三选一，按优先级：
      1. video 插座  —— 接入任意节点的 VIDEO 输出
      2. video_path  —— 填写视频文件的完整路径
      3. video_select —— 下拉框，列出 input 与 output 两个目录中现有的视频

    传输时以 512KB 分片从磁盘读取，内存占用与文件大小无关。

    输出：
      视频URL  —— 接口返回的访问地址
      创建时间 —— 上传完成时的 UTC 时间
    """

    CATEGORY = CATEGORY
    FUNCTION = "upload"
    OUTPUT_NODE = False
    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("视频URL", "创建时间")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "upload_url": (
                    "STRING",
                    {
                        "default": DEFAULT_UPLOAD_URL,
                        "tooltip": "上传接口地址。已预填一个可用的临时图床，"
                        "也可换成自己的端点。",
                    },
                ),
            },
            "optional": {
                "video": (
                    "VIDEO",
                    {
                        "tooltip": "接入视频。优先级最高。"
                    },
                ),
                "video_select": (
                    _dropdown_entries(),
                    {
                        "tooltip": "从 input 或 output 目录中选择现有视频文件。"
                        "列表在节点加载时生成，新文件需重启后出现。"
                    },
                ),
                "video_path": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": False,
                        "tooltip": "填写视频文件的完整路径，例如 D:\\videos\\result.mp4。",
                    },
                ),
                "timeout": (
                    "INT",
                    {
                        "default": 1800,
                        "min": 1,
                        "max": 9999,
                        "tooltip": "上传超时时间，单位秒。大文件请调大。",
                    },
                ),
                "stream_body": (
                    "BOOLEAN",
                    {
                        "default": False,
                        "tooltip": "关闭时先声明内容长度，速度更快；"
                        "开启则边读边发，不预先声明长度。",
                    },
                ),
            },
        }

    def upload(
        self,
        upload_url,
        video=None,
        video_select="",
        video_path="",
        timeout=1800,
        stream_body=False,
    ):
        endpoint = (upload_url or "").strip()
        if not endpoint:
            raise RuntimeError("请填写上传地址")

        scratch = tempfile.mkdtemp(prefix="videohost-")
        try:
            source, suffix = _to_file(video, video_path, video_select, scratch)
            began = time.time()
            status, body = _post(
                endpoint, source, int(timeout), "", bool(stream_body), suffix
            )
            elapsed = time.time() - began

            if not 200 <= status < 300:
                detail = json.dumps(body, ensure_ascii=False)[:400] if body else ""
                raise RuntimeError(f"上传失败 HTTP {status} {detail}")

            address = _address_of(body)
            if not address:
                detail = json.dumps(body, ensure_ascii=False)[:400] if body else "空响应"
                raise RuntimeError(f"响应中没有地址: {detail}")

            created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            return (address, created)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)


NODE_CLASS_MAPPINGS = {"VideoUploadToHost": VideoUploadToHost}
NODE_DISPLAY_NAME_MAPPINGS = {"VideoUploadToHost": "Upload to Host (AF)"}