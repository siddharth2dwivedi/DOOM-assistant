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
        inp = np.asarray(audio_f32, dtype=np.float32).reshape(1, -1)
        input_name = self._session.get_inputs()[0].name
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
