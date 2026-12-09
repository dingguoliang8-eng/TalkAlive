"""Tests for scripts/download_weights.py license gates, path alignment, and scripts/quickstart.sh syntax."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DOWNLOAD_SCRIPT = REPO_ROOT / "scripts" / "download_weights.py"
QUICKSTART_SCRIPT = REPO_ROOT / "scripts" / "quickstart.sh"
BACKEND_ROOT = REPO_ROOT / "backends" / "livetalking"


def _load_download_module():
    spec = importlib.util.spec_from_file_location("download_weights_mod", DOWNLOAD_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["download_weights_mod"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_download_weights_lists_all_4_gpu_engines():
    res = subprocess.run(
        [sys.executable, str(DOWNLOAD_SCRIPT), "--list"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    for engine in ("musetalk-1.5", "quicktalk", "wav2lip-256", "wav2lip-384"):
        assert engine in res.stdout


def test_download_weights_refuses_without_license_acceptance():
    res = subprocess.run(
        [sys.executable, str(DOWNLOAD_SCRIPT), "--engine", "quicktalk", "--dry-run"],
        capture_output=True,
        text=True,
        input="n\n",
        check=False,
    )
    assert res.returncode != 0
    combined = (res.stdout + res.stderr).lower()
    assert "insightface" in combined or "non-commercial" in combined or "research" in combined


def test_download_weights_dry_run_succeeds_with_accept_license():
    for engine in ("musetalk-1.5", "quicktalk", "wav2lip-256", "wav2lip-384"):
        res = subprocess.run(
            [
                sys.executable,
                str(DOWNLOAD_SCRIPT),
                "--engine",
                engine,
                "--dry-run",
                "--accept-license",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"{engine} dry-run failed: {res.stderr}"


def test_download_weights_paths_align_with_worker_and_docker():
    mod = _load_download_module()
    engines = mod.ENGINES

    # 1. Verify docker-compose.yml mounts ./weights -> /app/models
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    worker_svc = compose["services"]["livetalking-worker"]
    assert "./weights:/app/models:ro" in worker_svc["volumes"]
    worker_env = worker_svc["environment"]
    assert "/app/models/quicktalk" in worker_env["QUICKTALK_ASSET_ROOT"]
    assert "/app/models/wav2lip384.pth" in worker_env["W2L384_MODEL_PATH"]

    # 2. MuseTalk 1.5 paths align with utils.py, musetalk_avatar.py, and offline baker (no musetalk/ nesting)
    mt_files = {rel for rel, _url in engines["musetalk-1.5"].files}
    assert all(not p.startswith("musetalk/") for p in mt_files)
    assert "musetalkV15/unet.pth" in mt_files
    assert "musetalkV15/musetalk.json" in mt_files
    assert "sd-vae/config.json" in mt_files
    assert "sd-vae/diffusion_pytorch_model.safetensors" in mt_files
    assert "whisper/config.json" in mt_files
    assert "whisper/preprocessor_config.json" in mt_files
    assert "whisper/model.safetensors" in mt_files
    assert "face-parse-bisent/79999_iter.pth" in mt_files
    assert "face-parse-bisent/resnet18-5c106cde.pth" in mt_files
    assert "s3fd/s3fd.pth" in mt_files

    mt_utils_src = (BACKEND_ROOT / "avatars" / "musetalk" / "utils" / "utils.py").read_text(encoding="utf-8")
    assert '"musetalkV15", "unet.pth"' in mt_utils_src
    assert '"musetalkV15", "musetalk.json"' in mt_utils_src
    assert 'vae_type="sd-vae"' in mt_utils_src

    mt_avatar_src = (BACKEND_ROOT / "avatars" / "musetalk_avatar.py").read_text(encoding="utf-8")
    assert "./models/whisper" in mt_avatar_src

    # 3. Wav2Lip-256 & Wav2Lip-384 align with app.py and wav2lip_avatar.py
    w256_files = {rel for rel, _url in engines["wav2lip-256"].files}
    w384_files = {rel for rel, _url in engines["wav2lip-384"].files}
    assert "wav2lip.pth" in w256_files
    assert "s3fd/s3fd.pth" in w256_files
    assert "wav2lip384.pth" in w384_files
    assert "s3fd/s3fd.pth" in w384_files

    app_src = (BACKEND_ROOT / "app.py").read_text(encoding="utf-8")
    w2l_src = (BACKEND_ROOT / "avatars" / "wav2lip_avatar.py").read_text(encoding="utf-8")
    assert "./models/wav2lip.pth" in app_src
    assert "./models/wav2lip384.pth" in w2l_src

    # 4. QuickTalk has NO placeholder fake download and aligns with quicktalk/engine.py
    qt_spec = engines["quicktalk"]
    assert qt_spec.files == ()
    assert "README_PLACEHOLDER" not in qt_spec.manual_instructions
    qt_required = dict(qt_spec.required_paths)
    assert qt_required == {
        "quicktalk/checkpoints/quicktalk.pth": "file",
        "quicktalk/checkpoints/repair.npy": "file",
        "quicktalk/checkpoints/chinese-hubert-large": "dir",
    }
    qt_engine_src = (BACKEND_ROOT / "avatars" / "quicktalk" / "engine.py").read_text(encoding="utf-8")
    assert '"quicktalk.pth"' in qt_engine_src
    assert '"repair.npy"' in qt_engine_src
    assert '"chinese-hubert-large"' in qt_engine_src


def test_download_weights_quicktalk_check_mode_and_license_gate(tmp_path: Path):
    # License gate still enforced even with --check
    res_deny = subprocess.run(
        [
            sys.executable,
            str(DOWNLOAD_SCRIPT),
            "--engine",
            "quicktalk",
            "--target-dir",
            str(tmp_path),
            "--check",
        ],
        capture_output=True,
        text=True,
        input="no\n",
        check=False,
    )
    assert res_deny.returncode == 1
    assert "not accepted" in res_deny.stderr.lower()

    # Empty target_dir fails --check with exact missing paths
    res_missing = subprocess.run(
        [
            sys.executable,
            str(DOWNLOAD_SCRIPT),
            "--engine",
            "quicktalk",
            "--target-dir",
            str(tmp_path),
            "--check",
            "--accept-license",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_missing.returncode == 1
    assert "quicktalk.pth" in res_missing.stdout
    assert "repair.npy" in res_missing.stdout
    assert "chinese-hubert-large" in res_missing.stdout

    # Populate all required QuickTalk checkpoints -> --check passes
    ckpt = tmp_path / "quicktalk" / "checkpoints"
    (ckpt / "chinese-hubert-large").mkdir(parents=True)
    (ckpt / "quicktalk.pth").write_bytes(b"stub-model")
    (ckpt / "repair.npy").write_bytes(b"stub-mask")

    res_ok = subprocess.run(
        [
            sys.executable,
            str(DOWNLOAD_SCRIPT),
            "--engine",
            "quicktalk",
            "--target-dir",
            str(tmp_path),
            "--check",
            "--accept-license",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ok.returncode == 0, res_ok.stderr
    assert "[ok]" in res_ok.stdout


def test_quickstart_script_has_valid_bash_syntax():
    assert QUICKSTART_SCRIPT.is_file()
    res = subprocess.run(
        ["bash", "-n", str(QUICKSTART_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def test_download_weights_check_rejects_nonempty_dwpose_impostors(tmp_path: Path):
    weight_dir = tmp_path / "dwpose"
    weight_dir.mkdir()
    for name in ("dw-ll_ucoco_384.onnx", "yolox_l.onnx"):
        (weight_dir / name).write_text("impostor contents", encoding="utf-8")
    result = subprocess.run([
        sys.executable, str(DOWNLOAD_SCRIPT), "--engine", "dwpose", "--target-dir", str(tmp_path),
        "--check", "--accept-license",
    ], capture_output=True, text=True)
    assert result.returncode == 1, result.stdout
    assert result.stdout.count("[invalid]") == 2
    assert "dw-ll_ucoco_384.onnx" in result.stdout and "yolox_l.onnx" in result.stdout
    print(f"dwpose --check exit={result.returncode}, invalid={result.stdout.count('[invalid]')}")


def test_pinned_downloader_replaces_bad_bytes_and_reuses_verified_file(tmp_path: Path, monkeypatch):
    import hashlib
    from dataclasses import replace

    module = _load_download_module()
    good = b"valid fixture"
    bad = b"wrong fixture"
    assert len(good) == len(bad)
    path, url = module.ENGINES["dwpose"].files[0]
    spec = replace(
        module.ENGINES["dwpose"],
        files=((path, url),),
        integrity={path: module.FileIntegrity(size=len(good), sha256=hashlib.sha256(good).hexdigest())},
    )
    local = tmp_path / path
    local.parent.mkdir(parents=True)
    local.write_bytes(bad)

    def write_bad(_url, destination):
        destination.write_bytes(bad)

    monkeypatch.setattr(module.urllib.request, "urlretrieve", write_bad)
    assert module.check_engine_weights(spec, tmp_path)[0] is False
    assert module.download_engine(spec, tmp_path, dry_run=False) == 1
    assert local.read_bytes() == bad
    assert not list(local.parent.glob("*.part"))

    def write_good(_url, destination):
        destination.write_bytes(good)

    monkeypatch.setattr(module.urllib.request, "urlretrieve", write_good)
    assert module.download_engine(spec, tmp_path, dry_run=False) == 0
    assert local.read_bytes() == good
    assert module.check_engine_weights(spec, tmp_path)[0] is True

    def fail_fetch(*_args):
        raise AssertionError("valid file should be reused")

    monkeypatch.setattr(module.urllib.request, "urlretrieve", fail_fetch)
    assert module.download_engine(spec, tmp_path, dry_run=False) == 0
