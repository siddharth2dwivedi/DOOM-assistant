"""Interactive RAM-only enrollment & EN/HI/Hinglish speaker-verification benchmark.

NEVER saves raw audio to disk. Stores ONLY the averaged embedding in data/voiceprint.npz.
Usage: .\\.venv\\Scripts\\python.exe scripts\\bench_speaker_id.py
"""

from __future__ import annotations

import numpy as np
import sounddevice as sd

from doom.speaker_id import SpeakerVerifier, cosine_similarity

SR = 16000
DUR = 3.0


def record_ram(label: str, seconds: float = DUR) -> np.ndarray:
    input(f"\nPress ENTER, then speak ({seconds:.0f}s): {label}")
    print("  Recording in RAM...")
    audio = sd.rec(int(seconds * SR), samplerate=SR, channels=1, dtype="float32")
    sd.wait()
    print("  Captured (not saved to disk).")
    return audio.reshape(-1)


def main() -> None:
    sv = SpeakerVerifier(enabled=True, threshold=0.80)
    print("=== DOOM Speaker-ID Enrollment (RAM only, embedding saved to data/voiceprint.npz) ===")
    enroll_samples = [
        record_ram("Enrollment 1 (English): e.g. 'Hey DOOM, open calculator'"),
        record_ram("Enrollment 2 (Hindi): e.g. 'अरे डूम, समय बताओ'"),
        record_ram("Enrollment 3 (Hinglish): e.g. 'DOOM, volume kam kar do'"),
    ]
    res = sv.enroll_from_samples(enroll_samples, SR)
    print("ENROLL:", res)
    if not res.get("ok"):
        return

    with np.load(sv.voiceprint_path) as d:
        vp = d["embedding"].copy()

    def score_batch(title: str, prompts: list[str]) -> list[float]:
        scores: list[float] = []
        print(f"\n--- {title} ---")
        for p in prompts:
            a = record_ram(p)
            emb = sv._compute_embedding(a, SR)
            sc = cosine_similarity(vp, emb)
            scores.append(sc)
            print(f"  SCORE={sc:.3f} ({'ACCEPT' if sc >= sv.threshold else 'REJECT'} @ {sv.threshold:.2f})")
        return scores

    gen_en = score_batch("Genuine - English", ["English 1", "English 2"])
    gen_hi = score_batch("Genuine - Hindi", ["Hindi 1", "Hindi 2"])
    gen_hg = score_batch("Genuine - Hinglish", ["Hinglish 1", "Hinglish 2"])
    impostors = score_batch("Impostor (TV / YouTube / other voice)", ["Impostor 1", "Impostor 2", "Impostor 3"])
    replays = score_batch("Played-back recording of your own voice", ["Replay 1"])

    all_gen = gen_en + gen_hi + gen_hg
    for thr in (0.70, 0.75, 0.80, 0.85):
        fr = sum(1 for s in all_gen if s < thr)
        fa = sum(1 for s in impostors + replays if s >= thr)
        print(f"THRESHOLD={thr:.2f} | FalseReject={fr}/{len(all_gen)} | FalseAccept={fa}/{len(impostors) + len(replays)}")


if __name__ == "__main__":
    main()
