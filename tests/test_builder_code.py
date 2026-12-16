import asyncio
import logging
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DB_PATH", tempfile.mktemp(suffix=".db"))

SAMPLE_BUILDER_HEX = "0x26d8dc5aebe5a8892cc89139a7793c0005bb8f7e7202ff20d9adfa37e013a5eb"


def test_normalize_builder_code_defaults_and_validation(caplog):
    from app import executor

    assert executor._normalize_builder_code(None) is None
    assert executor._normalize_builder_code("") is None
    assert executor._normalize_builder_code("   \t\n ") is None

    assert executor._normalize_builder_code(SAMPLE_BUILDER_HEX) == SAMPLE_BUILDER_HEX
    upper_variant = "  0X" + SAMPLE_BUILDER_HEX[2:].upper() + " "
    assert executor._normalize_builder_code(upper_variant) == SAMPLE_BUILDER_HEX

    with caplog.at_level(logging.WARNING, logger="executor"):
        assert executor._normalize_builder_code("0x" + ("0" * 64)) is None
        assert executor._normalize_builder_code("not-hex") is None
        assert executor._normalize_builder_code("0x1234") is None
        assert executor._normalize_builder_code(SAMPLE_BUILDER_HEX[2:]) is None
    assert len(caplog.records) >= 4


def _install_fake_clob_sdk(monkeypatch, captured_kwargs):
    class FakeApiCreds:
        def __init__(self, key, secret, passphrase):
            self.api_key = key
            self.api_secret = secret
            self.api_passphrase = passphrase

    class FakeBuilderConfig:
        def __init__(self, builder_code=None):
            self.builder_code = builder_code

    class FakeClobClient:
        def __init__(self, **kwargs):
            captured_kwargs.append(kwargs)
            self.creds = None

        def set_api_creds(self, creds):
            self.creds = creds

        def create_or_derive_api_key(self):
            return FakeApiCreds("k", "s", "p")

    sdk_mod = types.ModuleType("py_clob_client_v2")
    sdk_mod.ApiCreds = FakeApiCreds
    sdk_mod.ClobClient = FakeClobClient

    clob_types_mod = types.ModuleType("py_clob_client_v2.clob_types")
    clob_types_mod.BuilderConfig = FakeBuilderConfig

    monkeypatch.setitem(sys.modules, "py_clob_client_v2", sdk_mod)
    monkeypatch.setitem(sys.modules, "py_clob_client_v2.clob_types", clob_types_mod)


def _run_coro(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_get_client_attaches_builder_config_only_when_configured(monkeypatch, tmp_path):
    from app import config, db, executor

    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test_builder.db"))
    monkeypatch.setattr(config, "PM_PRIVATE_KEY", "0x" + ("1" * 64))
    monkeypatch.setattr(config, "PM_SIGNATURE_TYPE", 0)
    db.init()

    # 1. Default (unset): builder_config is omitted from ClobClient(**base)
    captured_default = []
    _install_fake_clob_sdk(monkeypatch, captured_default)
    monkeypatch.setattr(config, "PM_BUILDER_CODE", "")
    monkeypatch.setattr(executor, "_client", None)
    _run_coro(executor._get_client())
    assert len(captured_default) == 1
    assert "builder_config" not in captured_default[0]

    # 2. Valid opt-in hex: BuilderConfig(builder_code=...) is passed
    captured_optin = []
    _install_fake_clob_sdk(monkeypatch, captured_optin)
    monkeypatch.setattr(config, "PM_BUILDER_CODE", "0X" + SAMPLE_BUILDER_HEX[2:].upper())
    monkeypatch.setattr(executor, "_client", None)
    _run_coro(executor._get_client())
    assert len(captured_optin) == 1
    assert captured_optin[0]["builder_config"].builder_code == SAMPLE_BUILDER_HEX

    # 3. Malformed value: warns and omits builder_config instead of crashing
    captured_bad = []
    _install_fake_clob_sdk(monkeypatch, captured_bad)
    monkeypatch.setattr(config, "PM_BUILDER_CODE", "invalid-code")
    monkeypatch.setattr(executor, "_client", None)
    _run_coro(executor._get_client())
    assert len(captured_bad) == 1
    assert "builder_config" not in captured_bad[0]
