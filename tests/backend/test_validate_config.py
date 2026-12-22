"""`validate-config`: validates the configuration without starting anything."""

from tests.backend.cli import run_cli


def test_a_valid_config_exits_with_zero(installation):
    output = installation.validate_config()

    assert output.code == 0, output.text


def test_a_typo_in_a_key_is_rejected_and_named(installation):
    installation.config["tts"]["server"]["extra_arg"] = ["--lang", "spanish"]

    output = installation.validate_config()

    assert output.code != 0
    assert " tts.server.extra_arg:" in output.text


def test_an_unknown_section_is_rejected(installation):
    installation.config["agent"] = {"type": "claude"}

    output = installation.validate_config()

    assert output.code != 0
    assert "agent" in output.text


def test_an_unknown_type_is_rejected_and_the_valid_ones_are_listed(installation):
    installation.config["llm"]["type"] = "ollama"

    output = installation.validate_config()

    assert output.code != 0
    assert "llm" in output.text
    assert "ollama" in output.text
    assert "'openai'" in output.text and "'fake'" in output.text


def test_the_fake_type_needs_no_server(installation):
    for port in ("llm", "stt", "tts", "delegated_agent"):
        installation.config[port] = {"type": "fake"}

    output = installation.validate_config()

    assert output.code == 0, output.text


def test_a_missing_binary_is_rejected_with_its_path(installation):
    installation.config["llm"]["server"]["binary"] = "bin/missing"

    output = installation.validate_config()

    assert output.code != 0
    assert " llm.server.binary:" in output.text
    assert str(installation.root / "bin/missing") in output.text


def test_a_binary_without_execute_permission_is_rejected(installation):
    installation.create_file("bin/not-executable", "#!/bin/sh\n")
    installation.config["stt"]["server"]["binary"] = "bin/not-executable"

    output = installation.validate_config()

    assert output.code != 0
    assert " stt.server.binary:" in output.text


def test_a_missing_model_is_rejected_with_its_path(installation):
    installation.config["tts"]["server"]["model"] = "models/qwen-tts-1.7B"

    output = installation.validate_config()

    assert output.code != 0
    assert " tts.server.model:" in output.text
    assert str(installation.root / "models/qwen-tts-1.7B") in output.text


def test_paths_are_relative_to_the_config_file_and_accept_a_tilde(installation):
    home = installation.root / "home"
    installation.create_binary("home/llama.cpp/llama-server")
    installation.env["HOME"] = str(home)
    installation.config["llm"]["server"]["binary"] = "~/llama.cpp/llama-server"

    output = installation.validate_config()

    assert output.code == 0, output.text


def test_the_missing_persona_files_are_all_named(installation):
    (installation.root / "persona/referencia.wav").unlink()
    (installation.root / "persona/referencia.txt").unlink()

    output = installation.validate_config()

    assert output.code != 0
    assert " persona.folder:" in output.text
    assert "referencia.wav" in output.text
    assert "referencia.txt" in output.text
    assert "prompt.txt" not in output.text


def test_a_persona_folder_that_does_not_exist_is_rejected(installation):
    installation.config["persona"]["folder"] = "other-persona"

    output = installation.validate_config()

    assert output.code != 0
    assert " persona.folder:" in output.text
    assert str(installation.root / "other-persona") in output.text


def test_a_prompt_without_the_name_placeholder_is_rejected(installation):
    installation.create_file("persona/prompt.txt", "Eres Eclipse, una asistente.")

    output = installation.validate_config()

    assert output.code != 0
    assert " persona.folder:" in output.text
    assert "{nombre}" in output.text


def test_the_claude_agent_with_the_subscription_and_no_token_is_rejected(installation):
    del installation.env["CLAUDE_CODE_OAUTH_TOKEN"]
    installation.env["ANTHROPIC_API_KEY"] = "sk-de-prueba"

    output = installation.validate_config()

    assert output.code != 0
    assert " delegated_agent:" in output.text
    assert "CLAUDE_CODE_OAUTH_TOKEN" in output.text


def test_the_claude_agent_with_api_key_and_no_api_key_is_rejected(installation):
    installation.config["delegated_agent"]["credential"] = "api_key"

    output = installation.validate_config()

    assert output.code != 0
    assert " delegated_agent:" in output.text
    assert "ANTHROPIC_API_KEY" in output.text


def test_the_claude_agent_with_api_key_does_not_need_the_token(installation):
    installation.config["delegated_agent"]["credential"] = "api_key"
    installation.env = {"ANTHROPIC_API_KEY": "sk-de-prueba"}

    output = installation.validate_config()

    assert output.code == 0, output.text


def test_the_claude_agent_without_a_credential_is_rejected(installation):
    del installation.config["delegated_agent"]["credential"]

    output = installation.validate_config()

    assert output.code != 0
    assert " delegated_agent.credential:" in output.text


def test_the_fake_agent_needs_no_credentials(installation):
    installation.env = {}
    installation.config["delegated_agent"] = {"type": "fake"}

    output = installation.validate_config()

    assert output.code == 0, output.text


def test_all_the_errors_come_out_together(installation):
    installation.config["llm"]["type"] = "ollama"
    installation.config["stt"]["server"]["model"] = "models/missing.gguf"
    installation.config["tts"]["server"]["device"] = "rocm"
    installation.config["web"]["web_port"] = 8000
    (installation.root / "persona/referencia.txt").unlink()
    del installation.env["CLAUDE_CODE_OAUTH_TOKEN"]

    output = installation.validate_config()

    assert output.code != 0
    for key in (
        " llm:",
        " stt.server.model:",
        " tts.server.device:",
        " web.web_port:",
        " persona.folder:",
        " delegated_agent:",
    ):
        assert key in output.text


def test_a_config_file_that_does_not_exist_is_rejected(tmp_path):

    output = run_cli("validate-config", "--config", str(tmp_path / "missing.toml"))

    assert output.code != 0
    assert "missing.toml" in output.text


def test_a_malformed_toml_is_rejected(installation):
    path = installation.create_file("broken.toml", "[llm\ntype = 'fake'\n")

    output = run_cli("validate-config", "--config", str(path))

    assert output.code != 0
    assert "broken.toml" in output.text


def test_the_qwentts_tts_needs_the_codec(installation):
    del installation.config["tts"]["server"]["codec"]

    output = installation.validate_config()

    assert output.code != 0
    assert " tts.server.codec:" in output.text


def test_a_missing_codec_is_rejected_with_its_path(installation):
    installation.config["tts"]["server"]["codec"] = "models/missing.gguf"

    output = installation.validate_config()

    assert output.code != 0
    assert " tts.server.codec:" in output.text
    assert str(installation.root / "models/missing.gguf") in output.text
