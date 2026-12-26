from pathlib import Path

from app.config import Config, mask_url, redact


def test_config_secrets_are_hidden_from_public_view_and_repr(tmp_path: Path):
    env = {
        "STATE_DIR": str(tmp_path / "state"),
        "TMDB_API_KEY": "tmdb-secret-0123456789",
        "PLEX_TOKEN": "plex-secret-abcdef",
        "PANEL_ACCOUNT_PASS": "account-pass-xyz",
        "PANEL_STREAM_PASS": "stream-pass-xyz",
        "MIN_FREE_GB": "25",
        "SUNDAY_START": "22:00",
        "WEB_PORT": "9090",
        "TZ": "America/Toronto",
    }
    cfg = Config.from_env(env=env, base_dir=tmp_path)
    assert cfg.min_free_gb == 25.0
    assert cfg.web_port == 9090
    assert cfg.tz == "America/Toronto"
    public = cfg.public_settings()
    text = repr(cfg) + repr(public)
    for secret in cfg.secret_values():
        assert secret not in text
    assert "tmdb_api_key" not in public


def test_config_invalid_values_fall_back_to_defaults(tmp_path: Path):
    cfg = Config.from_env(
        env={"MIN_FREE_GB": "beaucoup", "WEB_PORT": "x", "SUNDAY_START": "99:99"},
        base_dir=tmp_path,
    )
    assert cfg.min_free_gb == 20.0
    assert cfg.web_port == 8080
    assert cfg.sunday_start == "22:00"


def test_redact_masks_known_secrets_query_params_and_credentials():
    text = (
        "GET http://user:pass@host/movie/ABC/DEF/1.mp4?token=XYZ123&fid=9 "
        "with key=supersecret and tmdb=abc123"
    )
    masked = redact(text, ("supersecret", "abc123"))
    assert "supersecret" not in masked
    assert "abc123" not in masked
    assert "XYZ123" not in masked
    assert "user:pass" not in masked
    assert "token=***" in masked


def test_mask_url_hides_private_paths():
    assert mask_url("http://host/movie/SECRET/TOKEN/1.mp4") == "<URL masquée>"
