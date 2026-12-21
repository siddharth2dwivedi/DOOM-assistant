"""Optional local-only speaker verification (voice ID) interface for DOOM.

Privacy & safety rules:
- Zero torch / zero cloud upload / zero raw audio written to disk.
- Stores ONLY a normalized numerical voiceprint embedding in a git-ignored file
  (default: data/voiceprint.npz).
- Voice ID is ALWAYS an extra factor, NEVER a replacement for the confirmation gate.
- On model missing, voiceprint missing, or mismatch, DOOM explains why and falls
  back to the on-screen gold CONFIRM click.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

DEFAULT_VOICEPRINT_PATH = Path(__file__).resolve().parent.parent / "data" / "voiceprint.npz"
DEFAULT_MODEL_PATH = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "models"
    / "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
)


def extract_fbank_80(audio_f32: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
    """Compute mean-normalized 80-bin log-Mel filterbank features (1, T, 80) in pure NumPy.

    Matches CAM++ / WeSpeaker 16 kHz ONNX models (25 ms window, 10 ms hop, 512 FFT)
    without adding torch, torchaudio, or librosa.
    """
    sig = np.asarray(audio_f32, dtype=np.float32).reshape(-1)
    if sig.size < 400:
        sig = np.pad(sig, (0, 400 - sig.size))
    # Pre-emphasis
    sig = np.append(sig[0], sig[1:] - 0.97 * sig[:-1])
    frame_len = int(0.025 * sample_rate)  # 400 @ 16 kHz
    frame_step = int(0.010 * sample_rate)  # 160 @ 16 kHz
    n_fft = 512
    n_mels = 80

    num_frames = 1 + max(0, (sig.size - frame_len) // frame_step)
    frames = np.empty((num_frames, frame_len), dtype=np.float32)
    win = np.hanning(frame_len).astype(np.float32)
    for i in range(num_frames):
        s = i * frame_step
        frames[i] = sig[s : s + frame_len] * win

    mag = np.abs(np.fft.rfft(frames, n=n_fft)) ** 2
    # Mel filterbank (20 Hz .. 7600 Hz)
    low_mel = 2595.0 * np.log10(1.0 + 20.0 / 700.0)
    high_mel = 2595.0 * np.log10(1.0 + min(7600.0, sample_rate / 2.0) / 700.0)
    mel_pts = np.linspace(low_mel, high_mel, n_mels + 2)
    hz_pts = 700.0 * (10.0 ** (mel_pts / 2595.0) - 1.0)
    bins = np.floor((n_fft + 1) * hz_pts / sample_rate).astype(int)
    fbank = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        fl, fc, fr = bins[m - 1], bins[m], bins[m + 1]
        if fc > fl:
            fbank[m - 1, fl:fc] = (np.arange(fl, fc) - fl) / (fc - fl)
        if fr > fc:
            fbank[m - 1, fc:fr] = (fr - np.arange(fc, fr)) / (fr - fc)

    mel_spec = np.dot(mag, fbank.T)
    log_mel = np.log(np.maximum(mel_spec, 1e-10)).astype(np.float32)
    # CMVN (per-utterance mean subtraction)
    log_mel -= np.mean(log_mel, axis=0, keepdims=True)
    return log_mel[np.newaxis, :, :]


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Compute cosine similarity between two 1D embedding vectors."""
    va = np.asarray(a, dtype=np.float32).reshape(-1)
    vb = np.asarray(b, dtype=np.float32).reshape(-1)
    if va.size == 0 or vb.size == 0 or va.shape != vb.shape:
        return 0.0
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(va, vb) / (na * nb))


@dataclass(frozen=True)
class VerifyResult:
    """Outcome of one local speaker verification check."""

    verified: bool
    score: float
    reason: str
    fallback_to_onscreen: bool = True


EmbedFn = Callable[[np.ndarray, int], np.ndarray]


class SpeakerVerifier:
    """Local ONNX voiceprint enrollment and verification (stores embeddings only)."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        model_path: Path | None = None,
        voiceprint_path: Path | None = None,
        threshold: float = 0.72,
        embed_fn: EmbedFn | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.model_path = Path(model_path) if model_path else DEFAULT_MODEL_PATH
        self.voiceprint_path = Path(voiceprint_path) if voiceprint_path else DEFAULT_VOICEPRINT_PATH
        self.threshold = float(threshold)
        self._embed_fn = embed_fn
        self._session: Any | None = None

    def is_enrolled(self) -> bool:
        return self.voiceprint_path.exists()

    def _compute_embedding(self, audio_f32: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
        """Compute embedding via injected embed_fn or local onnxruntime session (RAM only)."""
        if self._embed_fn is not None:
            vec = np.asarray(self._embed_fn(audio_f32, sample_rate), dtype=np.float32).reshape(-1)
            norm = float(np.linalg.norm(vec))
            return vec / norm if norm > 0 else vec

        if not self.model_path.exists():
            raise FileNotFoundError(
                f"Speaker-ID ONNX model not found at '{self.model_path}'. Download approved model first."
            )
        import onnxruntime as ort

        if self._session is None:
            self._session = ort.InferenceSession(str(self.model_path), providers=["CPUExecutionProvider"])
        inp_meta = self._session.get_inputs()[0]
        input_name = inp_meta.name
        shape = list(inp_meta.shape or [])
        if len(shape) == 3 and shape[2] == 80:
            inp = extract_fbank_80(audio_f32, sample_rate)
        else:
            inp = np.asarray(audio_f32, dtype=np.float32).reshape(1, -1)
        out = self._session.run(None, {input_name: inp})[0]
        vec = np.asarray(out, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        return vec / norm if norm > 0 else vec

    def enroll_from_samples(self, samples: list[np.ndarray], sample_rate: int = 16000) -> dict[str, Any]:
        """Average embeddings from several in-memory phrases and store ONLY the vector (no audio)."""
        if not samples:
            return {"ok": False, "error": "At least one audio sample is required for enrollment."}
        try:
            vecs = [self._compute_embedding(s, sample_rate) for s in samples]
        except Exception as exc:
            return {"ok": False, "error": f"Enrollment unavailable: {exc}"}
        mean_vec = np.mean(np.stack(vecs, axis=0), axis=0).astype(np.float32)
        norm = float(np.linalg.norm(mean_vec))
        if norm > 0:
            mean_vec = mean_vec / norm
        self.voiceprint_path.parent.mkdir(parents=True, exist_ok=True)
        # Save ONLY the float32 embedding vector — NEVER raw audio waveforms!
        np.savez(self.voiceprint_path, embedding=mean_vec, sample_count=np.array([len(vecs)], dtype=np.int32))
        return {
            "ok": True,
            "samples": len(vecs),
            "embedding_dim": int(mean_vec.size),
            "message": f"Enrolled voiceprint from {len(vecs)} phrase(s) (embedding only, no audio saved).",
        }

    def delete_voiceprint(self) -> dict[str, Any]:
        if not self.voiceprint_path.exists():
            return {"ok": True, "deleted": False, "message": "No voiceprint stored."}
        self.voiceprint_path.unlink(missing_ok=True)
        return {"ok": True, "deleted": True, "message": "Voiceprint deleted."}

    def verify(self, audio_f32: np.ndarray | None, sample_rate: int = 16000) -> VerifyResult:
        """Verify spoken command audio against stored embedding locally."""
        if not self.enabled:
            return VerifyResult(False, 0.0, "Speaker verification is disabled in config.yaml.", fallback_to_onscreen=True)
        if not self.is_enrolled():
            return VerifyResult(False, 0.0, "No voiceprint enrolled yet. Use 'enroll my voice'.", fallback_to_onscreen=True)
        if audio_f32 is None or np.asarray(audio_f32).size == 0:
            return VerifyResult(False, 0.0, "No command audio provided for voice verification.", fallback_to_onscreen=True)
        try:
            with np.load(self.voiceprint_path) as data:
                enrolled = np.asarray(data["embedding"], dtype=np.float32)
            candidate = self._compute_embedding(audio_f32, sample_rate)
        except Exception as exc:
            return VerifyResult(False, 0.0, f"Voice verification error: {exc}", fallback_to_onscreen=True)

        score = cosine_similarity(enrolled, candidate)
        if score >= self.threshold:
            return VerifyResult(True, round(score, 3), f"Voice matched (score {score:.2f} >= {self.threshold:.2f}).", fallback_to_onscreen=False)
        return VerifyResult(
            False,
            round(score, 3),
            f"Voice mismatch (score {score:.2f} < {self.threshold:.2f}). Falling back to on-screen CONFIRM.",
            fallback_to_onscreen=True,
        )
