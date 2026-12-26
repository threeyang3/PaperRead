from paperflow.build_info import compatible, runtime_identity
from paperflow._version import __version__


def test_build_handshake_does_not_accept_old_or_patched_core():
    info = {"version": __version__, **runtime_identity()}
    assert compatible(info)
    for key in ("version", "build_id", "queue_schema", "capabilities"):
        assert not compatible({**info, key: None})
    assert not compatible({"version": __version__, "instance_id": "alive"})
    assert not compatible({**info, "build_id": "0" * 64})
    assert not compatible({**info, "capabilities": []})


def test_core_identity_matches_wheel_and_source_but_detects_patches(tmp_path, monkeypatch):
    from paperflow import build_info

    module = tmp_path / "core.py"
    module.write_bytes(b"version = 1\n")
    monkeypatch.setattr(build_info, "__file__", str(module))
    fingerprint = build_info._fingerprint.__wrapped__
    source = fingerprint()
    extra = tmp_path / "resources/integrations/extra/install.py"
    extra.parent.mkdir(parents=True)
    extra.write_text("# client-only resource", encoding="utf-8")
    module.write_bytes(b"version = 1\r\n")
    assert fingerprint() == source
    module.write_bytes(b"version = 2\n")
    assert fingerprint() != source
