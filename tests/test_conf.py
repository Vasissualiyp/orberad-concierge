from __future__ import annotations

from orberad.kernel.config import Config

from fleetfix import make_app
from orberad_concierge import conf
from orberad_concierge.conf import Conf
from orberad_concierge.engines import model_denied


def load(settings=None, config=None, backend=None):
    app = make_app(backend=backend, settings=settings, config=config)
    return Conf.load(app.api, app.booted.config, backend)


def test_defaults_send_nothing_to_a_model():
    found = load()
    assert not found.models_on and not found.tools_for_agents
    assert found.engine_order == ("claude", "opencode")
    assert found.claude_model == found.opencode_model == ""
    assert found.turn_timeout_s == 180 and found.turns_per_day == 200
    assert found.command("claude") == ["claude"]


def test_programs_environment_and_model_use_come_from_the_config_files_only():
    saved = {
        "models_on": True,
        "claude_command": ["/bin/false"],
        "opencode_command": ["/bin/false"],
        "env": {"KEY": "x"},
        "opencode_model": "example/other",
    }
    found = load(settings=saved)
    assert not found.models_on and not found.env and not found.opencode_model
    assert found.command("claude") == ["claude"] and found.command("opencode") == ["opencode"]
    config = {"plugins": {"concierge": {"claude_command": ["my-claude"], "env": {"A": "b"}}}}
    found = load(config=config)
    assert found.command("claude") == ["my-claude"] and found.env == {"A": "b"}


def test_every_setting_that_runs_or_sends_is_file_only():
    properties = conf.SCHEMA["properties"]
    for name in ("models_on", "opencode_model", "claude_command", "opencode_command"):
        assert properties[name]["x-file-only"] is True
        assert name not in conf.EDITABLE
    assert "env" not in properties and "env" in conf.FILE_ONLY


def test_command_falls_back_to_the_harness_of_the_base():
    found = load(config={"harness": {"claude": {"command": ["wrapped", "claude"]}}})
    assert found.command("claude") == ["wrapped", "claude"]


def test_bad_values_fall_back_to_the_default():
    found = load(
        settings={"turns_per_day": 0, "engine_order": "claude", "promote_kind": "codex"},
        config={"plugins": {"concierge": {"env": {"A": 1}}}},
    )
    assert found.turns_per_day == 200 and found.engine_order == ("claude", "opencode")
    assert found.promote_kind == "claude" and found.env == {}


def test_saved_settings_of_a_server_are_read_fresh(fleet):
    fleet.settings_save("concierge", {"claude_model": "small-one"}, None, None)
    assert load(backend=fleet).claude_model == "small-one"


def test_time_zone():
    assert str(load(settings={"timezone": "Europe/Paris"}).tz()) == "Europe/Paris"
    assert load(settings={"timezone": "No/Where"}).tz() is not None


def test_denied_models_with_alias_and_glob(isolated):
    (isolated / "config").mkdir(parents=True, exist_ok=True)
    (isolated / "config" / "config.toml").write_text(
        '[models]\ndeny = ["*forbidden*"]\n[models.alias]\nshort = "the-forbidden-one"\n'
    )
    assert Config({}).get("models.deny", []) == []
    assert model_denied("claude", "short") and model_denied("claude", "a-Forbidden-model")
    assert model_denied("claude", "") is None and model_denied("claude", "allowed") is None
