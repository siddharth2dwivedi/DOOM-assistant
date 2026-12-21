"""Tests for safe allowlisted power actions and local-only speaker verification."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest

from doom.config import load_config
from doom.fast_path import match_fast_path
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger
from doom.permissions import ConfirmationGate
from doom.power_tools import accept_confirmation, build_power_command, execute_power_abort, register_power_tools
from doom.registry import ToolRegistry
from doom.speaker_id import SpeakerVerifier, cosine_similarity
from doom.verifier import NON_IDEMPOTENT_TOOLS, is_safe_to_retry


def _make_stack(tmp_path, confirm_answer: bool = False, verifier: SpeakerVerifier | None = None):
    cfg = load_config()
    ks = KillSwitch()
    log = ActionLogger(tmp_path / "actions.jsonl")
    gate = ConfirmationGate(lambda *_: confirm_answer)
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, log, gate, ks)
    popen_calls: list[tuple] = []
    run_calls: list[tuple] = []

    def fake_popen(cmd, **kw):
        popen_calls.append((cmd, kw))
        return None

    def fake_run(cmd, **kw):
        run_calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    register_power_tools(
        reg,
        cfg,
        gate,
        ks,
        log,
        speaker_verifier=verifier,
        popen_fn=fake_popen,
        run_fn=fake_run,
        lock_fn=lambda: True,
    )
    return reg, gate, ks, log, popen_calls, run_calls


@pytest.mark.parametrize("kind", ["shutdown", "restart", "sleep", "hibernate", "lock", "sign_out"])
def test_dry_run_returns_fixed_allowlisted_command(tmp_path, kind: str) -> None:
    # Registry enforces IRREVERSIBLE gate even on dry_run; allow gate for dry-run inspection.
    reg, _, _, _, popen_calls, _ = _make_stack(tmp_path, confirm_answer=True)
    res = reg.dispatch("power_action", {"kind": kind, "countdown_seconds": 30, "dry_run": True})
    assert res["ok"] is True
    assert res["dry_run"] is True
    assert res["command"] == build_power_command(kind, 30)
    assert popen_calls == []  # Never executed in dry_run!


def test_disallowed_kind_rejected_and_never_retries(tmp_path) -> None:
    reg, _, _, _, popen_calls, _ = _make_stack(tmp_path, confirm_answer=True)
    res = reg.dispatch("power_action", {"kind": "format_disk"})
    assert res["ok"] is False
    assert res["step_failed"] == "allowlist"
    assert popen_calls == []
    assert "power_action" in NON_IDEMPOTENT_TOOLS
    assert is_safe_to_retry("power_action") is False


def test_unsaved_work_warning_and_cancel_prevents_execution(tmp_path) -> None:
    seen_prompts: list[dict] = []
    cfg = load_config()
    ks = KillSwitch()
    log = ActionLogger(tmp_path / "actions.jsonl")
    # First call is registry IRREVERSIBLE gate (allow to enter inner safety flow); second is detailed gold prompt (deny!).
    answers = iter([True, False])
    gate = ConfirmationGate(lambda name, args: (seen_prompts.append(args), next(answers, False))[1])
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, log, gate, ks)
    popen_calls: list = []
    register_power_tools(reg, cfg, gate, ks, log, popen_fn=lambda c, **kw: popen_calls.append((c, kw)))

    with patch("doom.power_tools.find_unsaved_windows", return_value=["*notes.txt - Notepad"]):
        res = reg.dispatch("power_action", {"kind": "shutdown", "countdown_seconds": 15})
    assert res["ok"] is False
    assert popen_calls == []
    assert any("unsaved" in str(p).lower() or p.get("unsaved_apps_warning") for p in seen_prompts)


def test_shutdown_uses_shell_false_and_abort_calls_shutdown_a(tmp_path) -> None:
    reg, _, _, _, popen_calls, run_calls = _make_stack(tmp_path, confirm_answer=True)
    res = reg.dispatch("power_action", {"kind": "shutdown", "countdown_seconds": 30})
    assert res["ok"] is True
    assert popen_calls[0][0] == ["shutdown.exe", "/s", "/t", "30"]
    assert popen_calls[0][1]["shell"] is False

    assert match_fast_path("ruko", {}) == ("power_abort", {})
    abort_res = reg.dispatch("power_abort")
    assert abort_res["ok"] is True
    assert run_calls[0][0] == ["shutdown.exe", "/a"]
    assert run_calls[0][1]["shell"] is False


def test_speaker_verifier_embedding_only_match_mismatch_and_delete(tmp_path) -> None:
    vp_path = tmp_path / "voiceprint.npz"

    def mock_embed(audio: np.ndarray, sr: int) -> np.ndarray:
        # Deterministic toy embedding purely for unit tests (never real audio ID)
        mean_val = float(np.mean(audio))
        return np.array([mean_val, 1.0 - abs(mean_val), 0.25], dtype=np.float32)

    sv = SpeakerVerifier(enabled=True, voiceprint_path=vp_path, threshold=0.95, embed_fn=mock_embed)
    owner_a = np.full(1600, 0.8, dtype=np.float32)
    owner_b = np.full(1600, 0.81, dtype=np.float32)
    other = np.full(1600, -0.7, dtype=np.float32)

    enr = sv.enroll_from_samples([owner_a, owner_b])
    assert enr["ok"] is True
    assert vp_path.exists()

    # Verify raw audio is NOT saved inside the voiceprint file!
    with np.load(vp_path) as saved:
        assert set(saved.files) == {"embedding", "sample_count"}
        assert saved["embedding"].shape == (3,)
        emb_copy = saved["embedding"].copy()

    # Match vs mismatch
    r_match = sv.verify(owner_a)
    assert r_match.verified is True
    r_miss = sv.verify(other)
    assert r_miss.verified is False
    assert r_miss.fallback_to_onscreen is True
    assert cosine_similarity(emb_copy, mock_embed(other, 16000)) < 0.95

    # Deletion removes file completely
    d = sv.delete_voiceprint()
    assert d["ok"] is True
    assert d["deleted"] is True
    assert not vp_path.exists()


def test_failed_voice_match_falls_back_to_onscreen_confirm(tmp_path) -> None:
    vp_path = tmp_path / "voiceprint.npz"
    sv = SpeakerVerifier(enabled=True, voiceprint_path=vp_path, threshold=0.9)
    reg, _, _, _, popen_calls, _ = _make_stack(tmp_path, confirm_answer=False, verifier=sv)
    res = reg.dispatch("power_action", {"kind": "restart"})
    assert res["ok"] is False
    assert popen_calls == []


def test_spoken_yes_rejected_without_verified_voice_id(tmp_path) -> None:
    # Spoken 'yes' MUST be rejected when voice ID is required and not verified
    assert accept_confirmation("spoken", voice_verified=False, voice_id_required=True) is False
    assert accept_confirmation("voice", voice_verified=False, voice_id_required=True) is False
    # On-screen click is accepted
    assert accept_confirmation("ui", voice_verified=False, voice_id_required=True) is True
    assert accept_confirmation("onscreen", voice_verified=False, voice_id_required=True) is True
    # Spoken 'yes' accepted ONLY when voice ID actually passed
    assert accept_confirmation("spoken", voice_verified=True, voice_id_required=True) is True
    # Timeout / empty / unknown is always cancel
    assert accept_confirmation("timeout", voice_verified=True, voice_id_required=True) is False
    assert accept_confirmation("", voice_verified=True, voice_id_required=True) is False

    # Verify power_action prompt flags require_onscreen_only=True when voice ID is disabled
    seen_prompts: list[dict] = []
    cfg = load_config()
    ks = KillSwitch()
    log = ActionLogger(tmp_path / "actions.jsonl")
    answers = iter([True, False])
    gate = ConfirmationGate(lambda name, args: (seen_prompts.append(args), next(answers, False))[1])
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, log, gate, ks)
    register_power_tools(reg, cfg, gate, ks, log, popen_fn=lambda *a, **kw: None)
    reg.dispatch("power_action", {"kind": "shutdown", "countdown_seconds": 30})
    inner_prompt = seen_prompts[-1]
    assert inner_prompt["require_onscreen_only"] is True
    assert inner_prompt["allow_spoken_confirm"] is False
