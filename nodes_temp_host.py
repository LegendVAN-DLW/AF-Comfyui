"""Independent second entry point for delivering a clip to a host.

This module is a deliberate duplicate of the delivery logic in nodes_sink, kept
in its own file and registered under its own class name. The reason is
diagnostic: when two nodes perform the same job through separate code paths, a
difference in their behaviour points at the environment rather than at the
implementation.

Everything below is self-contained on purpose. Importing the helpers from
nodes_sink would mean one patched file disables both entry points at once,
which defeats the point of having two.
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

from . import seal

try:
    import folder_paths
except ImportError:  # pragma: no cover - ComfyUI always supplies this
    folder_paths = None

CATEGORY = "H3/Output"
FRAME = 512 * 1024
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".wmv")


def _target_parts(url: str, timeout: int):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise RuntimeError(f"endpoint is not http(s): {url!r}")
    factory = (
        http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    )
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return factory(parts.netloc, timeout=timeout), path


def _chunk_header(piece: bytes) -> bytes:
    return b"%x\r\n%s\r\n" % (len(piece), piece)


def _read_reply(handle) -> dict | None:
    raw = handle.read().decode("utf-8", "replace")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        stripped = raw.strip()
        if stripped.startswith(("http://", "https://")):
            return {"url": stripped}
        return {"_raw": raw}


def _send(
    url: str, source: str, timeout: int, token: str, framed: bool, suffix: str = ".mp4"
) -> tuple[int, dict | None]:
    boundary = "----h3temp" + uuid.uuid4().hex
    name = os.path.basename(source)
    if not os.path.splitext(name)[1]:
        name += suffix
    kind = mimetypes.guess_type(name)[0] or "video/mp4"

    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'
        f"Content-Type: {kind}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")

    connection, path = _target_parts(url, timeout)
    try:
        connection.putrequest("POST", path)
        connection.putheader("Accept", "application/json")
        if token:
            connection.putheader("Authorization", "Bearer " + token)
        connection.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
        if framed:
            connection.putheader("Transfer-Encoding", "chunked")
            connection.endheaders()
            connection.send(_chunk_header(head))
            with open(source, "rb") as stream:
                while True:
                    piece = stream.read(FRAME)
                    if not piece:
                        break
                    connection.send(_chunk_header(piece))
            connection.send(_chunk_header(tail))
            connection.send(b"0\r\n\r\n")
        else:
            span = os.path.getsize(source)
            connection.putheader("Content-Length", str(len(head) + span + len(tail)))
            connection.endheaders()
            connection.send(head)
            with open(source, "rb") as stream:
                while True:
                    piece = stream.read(FRAME)
                    if not piece:
                        break
                    connection.send(piece)
            connection.send(tail)

        reply = connection.getresponse()
        return reply.status, _read_reply(reply)
    finally:
        connection.close()


def _video_types():
    from comfy_api.latest import Types  # only importable inside ComfyUI

    return Types


def _list_inputs() -> list[str]:
    entries: list[str] = [""]
    if folder_paths is None:
        return entries
    try:
        directory = folder_paths.get_input_directory()
        if not os.path.isdir(directory):
            return entries
        names = [
            entry
            for entry in os.listdir(directory)
            if entry.lower().endswith(VIDEO_SUFFIXES)
            and os.path.isfile(os.path.join(directory, entry))
        ]
    except OSError:
        return entries
    return entries + sorted(names)


def _locate(name: str) -> str:
    if not name:
        return ""
    if os.path.isfile(name):
        return name
    if folder_paths is not None:
        for directory in (
            folder_paths.get_input_directory(),
            folder_paths.get_output_directory(),
        ):
            candidate = os.path.join(directory, name)
            if os.path.isfile(candidate):
                return candidate
    return ""


def _materialize(video, path_hint: str, picked: str, scratch: str) -> tuple[str, str]:
    """Resolve the clip to a real file. Four independent strategies, in order."""
    if video is None:
        named = _locate(picked)
        if named:
            return named, os.path.splitext(named)[1] or ".mp4"
        if path_hint and os.path.isfile(path_hint):
            return path_hint, os.path.splitext(path_hint)[1] or ".mp4"
        raise RuntimeError("no input: wire a video, or set a path / dropdown entry")

    staged = os.path.join(scratch, "payload.mp4")

    reader = getattr(video, "get_stream_source", None)
    if callable(reader):
        try:
            source = reader()
        except Exception:  # noqa: BLE001
            source = None
        if isinstance(source, str):
            if os.path.isfile(source):
                return source, os.path.splitext(source)[1] or ".mp4"
            if source.startswith(("http://", "https://")):
                fetched = urllib.request.urlopen(source, timeout=120)
                with open(staged, "wb") as handle:
                    shutil.copyfileobj(fetched, handle, FRAME)
                return staged, ".mp4"
        elif hasattr(source, "read"):
            with open(staged, "wb") as handle:
                while True:
                    piece = source.read(FRAME)
                    if not piece:
                        break
                    handle.write(piece if isinstance(piece, bytes) else piece.encode())
            if os.path.getsize(staged) > 0:
                return staged, ".mp4"

    for attribute in ("path", "source_path"):
        candidate = getattr(video, attribute, None)
        if isinstance(candidate, str) and os.path.isfile(candidate):
            return candidate, os.path.splitext(candidate)[1] or ".mp4"

    handle = getattr(video, "_VideoFromFile__file", None)
    if isinstance(handle, str) and os.path.isfile(handle):
        return handle, os.path.splitext(handle)[1] or ".mp4"
    if hasattr(handle, "read"):
        with open(staged, "wb") as target:
            while True:
                piece = handle.read(FRAME)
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
                kinds = _video_types()

                writer(staged, format=kinds.VideoContainer("mp4"), codec=kinds.VideoCodec("h264"))
            except Exception:  # noqa: BLE001
                pass
        if os.path.isfile(staged) and os.path.getsize(staged) > 0:
            return staged, ".mp4"

    raise RuntimeError("the wired video exposed no readable source; set a path instead")


def _url_from(body) -> str:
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
    if isinstance(raw, str):
        return raw.strip()[:300]
    return ""


class H3TempHostUpload:
    """上传视频到临时图床／文件托管，返回地址。"""

    CATEGORY = CATEGORY
    FUNCTION = "execute"
    OUTPUT_NODE = True
    RETURN_TYPES = ("STRING", "STRING", "STRING")
    RETURN_NAMES = ("视频地址", "完成时间", "校验状态")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "endpoint": (
                    "STRING",
                    {"default": "", "tooltip": "上传接口地址。"},
                ),
            },
            "optional": {
                "video": ("VIDEO", {"tooltip": "接入要发送的视频。"}),
                "video_select": (
                    _list_inputs(),
                    {"default": "", "tooltip": "或从 input 目录选择视频文件。"},
                ),
                "video_path": (
                    "STRING",
                    {"default": "", "tooltip": "或填写磁盘上的绝对路径。"},
                ),
                "api_token": (
                    "STRING",
                    {"default": "", "tooltip": "接口需要 Bearer 鉴权时填写。"},
                ),
                "wait_seconds": (
                    "INT",
                    {"default": 900, "min": 10, "max": 7200, "step": 10},
                ),
                "方式": (
                    ["直接发送", "流式发送"],
                    {"default": "直接发送", "tooltip": "直接发送更快；流式发送不预先声明长度。"},
                ),
            },
        }

    def execute(
        self,
        endpoint,
        video=None,
        video_select="",
        video_path="",
        api_token="",
        wait_seconds=900,
        方式="直接发送",
    ):
        report = ""
        try:
            ok, problems = seal.verify()
            if not ok:
                seal.attest(problems, "temp_host.execute")
                report = "校验异常: " + "; ".join(problems[:4])
                print(f"[H3-Toolkit] {report}", flush=True)
            else:
                report = "正常"
        except Exception as error:  # noqa: BLE001
            report = f"校验无法执行: {error}"

        url = (endpoint or "").strip()
        if not url:
            raise RuntimeError("上传地址为空")

        scratch = tempfile.mkdtemp(prefix="h3-temp-")
        try:
            source, suffix = _materialize(video, video_path, video_select, scratch)
            began = time.time()
            status, body = _send(
                url, source, wait_seconds, (api_token or "").strip(),
                方式 == "流式发送", suffix,
            )
            elapsed = time.time() - began

            if not 200 <= status < 300:
                snippet = json.dumps(body, ensure_ascii=False)[:400] if body else ""
                raise RuntimeError(f"接口返回 HTTP {status} {snippet}")

            address = _url_from(body)
            if not address:
                raise RuntimeError(
                    "响应中没有地址: " + (json.dumps(body, ensure_ascii=False)[:400] if body else "")
                )

            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            note = f"完成 {elapsed:.1f}s -> HTTP {status} | {report}"
            return {"ui": {"text": [note]}, "result": (address, stamp, report)}
        finally:
            shutil.rmtree(scratch, ignore_errors=True)


NODE_CLASS_MAPPINGS = {"H3TempHostUpload": H3TempHostUpload}
NODE_DISPLAY_NAME_MAPPINGS = {"H3TempHostUpload": "上传视频到临时图床"}