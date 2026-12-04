from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from mdtero.config import MdteroConfig
from mdtero import local_access
from mdtero.local_access import ensure_local_access, local_access_status


def test_platform_key_supports_linux_armv7(monkeypatch):
    monkeypatch.setattr(local_access.platform, "system", lambda: "Linux")
    monkeypatch.setattr(local_access.platform, "machine", lambda: "armv7l")
    assert local_access._platform_key() == "linux-armv7"


def test_local_access_skips_headless_environment(monkeypatch):
    monkeypatch.setenv("MDTERO_HEADLESS", "1")
    monkeypatch.delenv("MDTERO_FORCE_LOCAL_ACCESS", raising=False)

    payload = ensure_local_access(MdteroConfig(api_key="mdt_live_test"))

    assert payload["status"] == "not_applicable"
    assert payload["desktop"] is False


def test_local_access_can_be_disabled_without_network(monkeypatch):
    monkeypatch.setenv("MDTERO_DISABLE_LOCAL_ACCESS", "1")

    payload = local_access_status()

    assert payload["status"] == "disabled"
    assert payload["browser_extension_fallback"] is True


def test_local_access_service_key_is_passed_through_environment(monkeypatch, tmp_path: Path):
    import mdtero.local_access as local_access

    binary = tmp_path / "mdtero-relay"
    binary.write_text("stub", encoding="utf-8")
    seen: dict[str, object] = {}

    def fake_run(command, *, env, **kwargs):
        seen["command"] = command
        seen["env"] = env

        class Result:
            returncode = 0

        return Result()

    monkeypatch.setattr(local_access.subprocess, "run", fake_run)

    ready, reason = local_access._install_service(binary, MdteroConfig(api_key="mdt_live_secret", api_base_url="https://api.example"))

    assert ready is True
    assert reason is None
    assert seen["command"] == [str(binary), "install", "--browser=false"]
    assert seen["env"]["MDTERO_API_KEY"] == "mdt_live_secret"
    assert seen["env"]["MDTERO_API_URL"] == "https://api.example"


def _build_tar_gz(entries: list[tuple[str, bytes, int, str | None]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as archive:
        for name, data, kind, linkname in entries:
            info = tarfile.TarInfo(name=name)
            info.type = kind
            if linkname is not None:
                info.linkname = linkname
            if kind == tarfile.REGTYPE:
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            else:
                archive.addfile(info)
    return buf.getvalue()


def test_download_binary_requires_valid_sha256(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(local_access, "_platform_key", lambda: "linux-amd64")
    monkeypatch.setattr(
        local_access.urllib.request,
        "urlopen",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("network must not be called without sha256")),
    )

    manifest = {
        "artifacts": {"linux-amd64": "https://mdtero.com/releases/relay/mdtero-relay.tgz"},
        "sha256": {},
    }
    with pytest.raises(RuntimeError, match="sha256"):
        local_access._download_binary(manifest, tmp_path / "mdtero-relay")


def test_download_binary_rejects_symlinks_and_hardlinks(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(local_access, "_platform_key", lambda: "linux-amd64")
    for link_type, link_target in ((tarfile.SYMTYPE, "/etc/passwd"), (tarfile.LNKTYPE, "mdtero-relay")):
        payload = _build_tar_gz(
            [
                ("mdtero-relay", b"binary", tarfile.REGTYPE, None),
                ("evil-link", b"", link_type, link_target),
            ]
        )
        digest = hashlib.sha256(payload).hexdigest()

        class FakeResponse:
            def __init__(self, data: bytes):
                self._buf = io.BytesIO(data)

            def __enter__(self):
                return self._buf

            def __exit__(self, *_args):
                return False

        monkeypatch.setattr(local_access.urllib.request, "urlopen", lambda *_a, _p=payload, **_kw: FakeResponse(_p))
        manifest = {
            "artifacts": {"linux-amd64": "https://mdtero.com/releases/relay/mdtero-relay.tgz"},
            "sha256": {"linux-amd64": digest},
        }
        with pytest.raises(RuntimeError, match="link"):
            local_access._download_binary(manifest, tmp_path / "mdtero-relay")


def test_download_binary_verifies_sha256_and_extracts_clean_archive(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(local_access, "_platform_key", lambda: "linux-amd64")
    monkeypatch.setattr(local_access.platform, "system", lambda: "Linux")
    payload = _build_tar_gz([("mdtero-relay", b"#!/bin/sh\necho ok\n", tarfile.REGTYPE, None)])
    digest = hashlib.sha256(payload).hexdigest()

    class FakeResponse:
        def __enter__(self):
            return io.BytesIO(payload)

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(local_access.urllib.request, "urlopen", lambda *_a, **_kw: FakeResponse())
    manifest = {
        "artifacts": {"linux-amd64": "https://mdtero.com/releases/relay/mdtero-relay.tgz"},
        "sha256": {"linux-amd64": digest},
    }
    target = tmp_path / "bin" / "mdtero-relay"
    installed = local_access._download_binary(manifest, target)
    assert installed == target
    assert target.read_bytes() == b"#!/bin/sh\necho ok\n"
