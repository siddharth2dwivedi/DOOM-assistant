"""Gemini Live API voice backend with native audio, barge-in, and 30s idle close.

Note: Audio is streamed strictly in memory (PCM bytes) and never saved to disk.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

from doom.config import DoomConfig
from doom.killswitch import KillSwitch
from doom.logger import LatencyLogger
from doom.registry import ToolRegistry
from doom.voice.base import VoiceBackend, VoiceCallbacks


class GeminiLiveBackend(VoiceBackend):
    """Bidirectional audio session using google-genai client.aio.live.connect."""

    def __init__(
        self,
        config: DoomConfig,
        registry: ToolRegistry,
        kill_switch: KillSwitch,
        callbacks: VoiceCallbacks | None = None,
        latency_logger: LatencyLogger | None = None,
        on_failure: Any | None = None,
    ) -> None:
        self.config = config
        self.registry = registry
        self.kill_switch = kill_switch
        self.callbacks = callbacks or VoiceCallbacks()
        self.latency_logger = latency_logger or LatencyLogger()
        self._on_failure = on_failure
        self._speaking = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

        self.kill_switch.register_callback(self.close_session)

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def start_listening(self) -> None:
        """Start or barge into a Live API voice session."""
        if not self.config.api_key:
            self.callbacks.on_state("error")
            self.callbacks.on_error("GEMINI_API_KEY is missing in .env.")
            return

        # Barge-in: if currently speaking, interrupt immediately.
        if self._speaking:
            self.stop_speaking()

        if self._thread and self._thread.is_alive():
            return

        self.kill_switch.reset()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop_speaking(self) -> None:
        """Cut off audio playback immediately."""
        self._speaking = False
        self.callbacks.on_state("listening")

    def close_session(self) -> None:
        """Stop audio streaming and close the async Live session."""
        self._stop_event.set()
        self._speaking = False
        self.callbacks.on_state("idle")

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._session_main())
        except Exception as exc:
            short_err = str(exc).splitlines()[0][:120]
            if self._on_failure is not None:
                self._on_failure(short_err)
            else:
                self.callbacks.on_state("error")
                self.callbacks.on_error(f"Live API unavailable: {short_err}")
        finally:
            self._speaking = False
            loop.close()
            self._loop = None

    async def _session_main(self) -> None:
        import numpy as np
        import sounddevice as sd
        from google import genai
        from google.genai import types

        t_connect = time.perf_counter()
        client = genai.Client(
            api_key=self.config.api_key,
            http_options={"api_version": self.config.api_version},
        )
        tool_decls = [
            types.FunctionDeclaration(
                name=spec.name,
                description=spec.description,
                parameters=spec.parameters,
            )
            for spec in self.registry.list_tools()
        ]
        # Note: gemini-3.8-live does NOT support thinkingLevel; omit it.
        live_config: dict[str, Any] = {
            "response_modalities": ["AUDIO"],
            "system_instruction": self.config.persona,
            "tools": [{"function_declarations": [d.model_dump(exclude_none=True) for d in tool_decls]}]
            if tool_decls
            else [],
        }

        self.callbacks.on_state("listening")
        idle_limit = float(self.config.session_idle_timeout_seconds)
        last_activity = time.monotonic()

        async with client.aio.live.connect(model=self.config.live_model, config=live_config) as session:
            connect_ms = (time.perf_counter() - t_connect) * 1000.0
            self.latency_logger.log("live_connect", {"connect": connect_ms}, connect_ms)

            audio_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=32)
            loop = asyncio.get_running_loop()

            def _mic_callback(indata: Any, frames: int, time_info: Any, status: Any) -> None:
                if self._stop_event.is_set() or self.kill_switch.is_triggered:
                    return
                pcm = (indata[:, 0] * 32767.0).astype(np.int16)
                level = float(np.sqrt(np.mean(indata[:, 0] ** 2))) if frames else 0.0
                self.callbacks.on_level(min(1.0, level * 8.0))
                raw_bytes = pcm.tobytes()
                try:
                    loop.call_soon_threadsafe(audio_queue.put_nowait, raw_bytes)
                except asyncio.QueueFull:
                    pass

            async def _send_audio() -> None:
                nonlocal last_activity
                while not self._stop_event.is_set() and not self.kill_switch.is_triggered:
                    if time.monotonic() - last_activity > idle_limit:
                        self._stop_event.set()
                        break
                    try:
                        chunk = await asyncio.wait_for(audio_queue.get(), timeout=0.25)
                    except asyncio.TimeoutError:
                        continue
                    last_activity = time.monotonic()
                    await session.send_realtime_input(
                        audio={"data": chunk, "mime_type": f"audio/pcm;rate={self.config.sample_rate}"}
                    )

            async def _receive_loop() -> None:
                nonlocal last_activity
                out_stream = sd.RawOutputStream(samplerate=24000, channels=1, dtype="int16")
                out_stream.start()
                try:
                    while not self._stop_event.is_set() and not self.kill_switch.is_triggered:
                        async for message in session.receive():
                            if self._stop_event.is_set() or self.kill_switch.is_triggered:
                                break
                            last_activity = time.monotonic()

                            tool_call = getattr(message, "tool_call", None)
                            if tool_call and getattr(tool_call, "function_calls", None):
                                self.callbacks.on_state("thinking")
                                responses = []
                                for fc in tool_call.function_calls:
                                    name = getattr(fc, "name", "")
                                    args = dict(getattr(fc, "args", None) or {})
                                    self.callbacks.on_action(f"Running {name}...")
                                    res = self.registry.dispatch(name, args)
                                    # Always show outcome so UI never stays stuck on "Running <tool>..."
                                    self.callbacks.on_action(
                                        str(res.get("message") or res.get("error") or "Done.")
                                    )
                                    responses.append(
                                        {
                                            "id": getattr(fc, "id", None),
                                            "name": name,
                                            "response": res,
                                        }
                                    )
                                await session.send_tool_response(function_responses=responses)
                                continue

                            server_content = getattr(message, "server_content", None)
                            if server_content is None:
                                continue

                            # Native server-side interruption (barge-in).
                            if getattr(server_content, "interrupted", False):
                                self._speaking = False
                                self.callbacks.on_state("listening")
                                continue

                            model_turn = getattr(server_content, "model_turn", None)
                            if model_turn and getattr(model_turn, "parts", None):
                                for part in model_turn.parts:
                                    inline = getattr(part, "inline_data", None)
                                    if inline and getattr(inline, "data", None):
                                        self._speaking = True
                                        self.callbacks.on_state("speaking")
                                        # Offload blocking PortAudio write so websocket keepalive pings never starve.
                                        await asyncio.to_thread(out_stream.write, inline.data)
                                    text = getattr(part, "text", None)
                                    if text:
                                        self.callbacks.on_reply(text)

                            if getattr(server_content, "turn_complete", False):
                                self._speaking = False
                                self.callbacks.on_state("listening")
                finally:
                    out_stream.stop()
                    out_stream.close()

            with sd.InputStream(
                samplerate=self.config.sample_rate,
                channels=self.config.channels,
                dtype="float32",
                blocksize=1024,
                callback=_mic_callback,
            ):
                await asyncio.gather(_send_audio(), _receive_loop())
        self.callbacks.on_state("idle")
