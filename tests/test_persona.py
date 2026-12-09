"""Persona loading, composition and Modelfile export."""

import pytest

from molt.persona import (
    PersonaError,
    compose_system,
    list_personas,
    load_persona,
    modelfile_text,
    resolve_persona,
)


def test_default_persona_is_available():
    assert "esoteric_helper" in list_personas()


def test_load_default_persona_has_the_voice():
    text = load_persona()
    assert "Mike's Esoteric Helper" in text
    assert "first name" in text
    assert "preferred language" in text


def test_load_by_name_with_or_without_suffix():
    assert load_persona("esoteric_helper") == load_persona("esoteric_helper.md")


def test_load_from_an_explicit_path(tmp_path):
    path = tmp_path / "custom.md"
    path.write_text("You are a patient tutor.", encoding="utf-8")
    assert load_persona(str(path)) == "You are a patient tutor."


def test_missing_persona_names_the_available_ones():
    with pytest.raises(PersonaError) as excinfo:
        load_persona("does_not_exist")
    assert "esoteric_helper" in str(excinfo.value)


def test_resolve_persona_passes_empty_through():
    assert resolve_persona(None) == ""
    assert resolve_persona("  ") == ""


def test_compose_puts_persona_first():
    system = compose_system("You are Mike's helper.", "Improve the algorithm.")
    assert system.startswith("You are Mike's helper.")
    assert system.endswith("Improve the algorithm.")


def test_compose_without_persona_returns_instructions():
    assert compose_system("", "Improve the algorithm.") == "Improve the algorithm."


def test_modelfile_has_a_system_block_and_parameters():
    text = modelfile_text("You are Mike's helper.", base_model="llama3.2:1b")
    assert "FROM llama3.2:1b" in text
    assert 'SYSTEM """' in text
    assert "You are Mike's helper." in text
    assert "PARAMETER temperature 0.7" in text
    assert "PARAMETER num_ctx 8192" in text


def test_modelfile_rejects_empty_persona():
    with pytest.raises(PersonaError):
        modelfile_text("   ")


def test_modelfile_rejects_triple_quote():
    with pytest.raises(PersonaError):
        modelfile_text('bad """ text')
