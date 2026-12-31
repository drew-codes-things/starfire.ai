from __future__ import annotations

import asyncio
import os
import tempfile

import httpx

from atomic_io import discard_temp_file
from capped_replies import IDENTITY_ENCODING, asked_with_a_cap, drop_the_body_of_a_redirect, pieces_to_save

VALID_QUALITIES = {"low", "medium", "high"}
HF_VOICES_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
TIMEOUT = 60.0
MAX_VOICE_BYTES = 1024 ** 3

def is_installed() -> bool:
    import shutil
    return shutil.which("piper") is not None

async def generate(text: str, voice_model_path: str) -> bytes:
    if not is_installed():
        raise RuntimeError("piper is not installed - restart starfire.ai to trigger the automatic dependency "
                            "install, or run 'pip install piper-tts' yourself")
    if not os.path.isfile(voice_model_path):
        raise RuntimeError(f"voice model not found: {voice_model_path}")

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        out_path = tmp.name
    try:
        proc = await asyncio.create_subprocess_exec(
            "piper", "--model", voice_model_path, "--output_file", out_path,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(text.encode("utf-8")), timeout=TIMEOUT)
        if proc.returncode != 0:
            raise RuntimeError(f"piper failed: {stderr.decode('utf-8', errors='replace')[:400]}")
        with open(out_path, "rb") as f:
            return f.read()
    except asyncio.TimeoutError as e:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise RuntimeError(f"piper timed out after {TIMEOUT:.0f}s") from e
    finally:
        discard_temp_file(out_path)

def voice_url(voice_name: str, quality: str) -> tuple[str, str]:
    if quality not in VALID_QUALITIES:
        quality = "medium"
    lang_region, speaker = voice_name.split("-", 1)
    lang = lang_region.split("_")[0]
    base = f"{HF_VOICES_BASE}/{lang}/{lang_region}/{speaker}/{quality}/{voice_name}-{quality}"
    return base + ".onnx", base + ".onnx.json"

async def pull_voice(voice_name: str, quality: str, dest_dir: str):
    onnx_url, json_url = voice_url(voice_name, quality)
    if not os.path.isdir(dest_dir):
        raise RuntimeError(f"voices directory does not exist: {dest_dir}")

    onnx_path = os.path.join(dest_dir, os.path.basename(onnx_url))
    json_path = os.path.join(dest_dir, os.path.basename(json_url))
    tmp_path = onnx_path + ".part"

    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None), follow_redirects=True,
                                 event_hooks={"response": [drop_the_body_of_a_redirect]}) as client:
        async with client.stream("GET", onnx_url, headers={"Accept-Encoding": IDENTITY_ENCODING}) as r:
            r.raise_for_status()
            total = int(r.headers["content-length"]) if "content-length" in r.headers else None
            downloaded = 0
            try:
                with open(tmp_path, "wb") as f:
                    async for chunk in pieces_to_save(r, MAX_VOICE_BYTES):
                        f.write(chunk)
                        downloaded += len(chunk)
                        yield downloaded, total
            except BaseException:
                discard_temp_file(tmp_path)
                raise
        os.replace(tmp_path, onnx_path)

        r = await asked_with_a_cap(client, "GET", json_url)
        r.raise_for_status()
        with open(json_path, "wb") as f:
            f.write(r.content)
