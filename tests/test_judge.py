"""Judge construction and the TUI factories that use it."""

from molt.config import Config
from molt.judge import build_judge
from molt.tui import make_engine_factory as make_greenhouse
from molt.tui2 import make_engine_factory as make_workbench


class Writer:
    model = "writer"
    is_dry_run = False


def test_build_judge_uses_the_configured_model(tmp_path):
    config = Config(model="writer", judge_model="judge", log_dir=tmp_path)
    judge = build_judge(config, Writer())
    assert judge.llm.model == "judge"
    assert judge.llm.temperature == 0.0


def test_build_judge_falls_back_to_the_writer(tmp_path):
    config = Config(model="writer", judge_model="", log_dir=tmp_path)
    writer = Writer()
    assert build_judge(config, writer).llm is writer


def test_build_judge_ignores_a_judge_equal_to_the_writer(tmp_path):
    config = Config(model="writer", judge_model="writer", log_dir=tmp_path)
    writer = Writer()
    assert build_judge(config, writer).llm is writer


def test_both_tui_factories_wire_the_judge_and_the_run_dir(tmp_path):
    config = Config(model="writer", judge_model="judge", log_dir=tmp_path)
    for make in (make_greenhouse, make_workbench):
        engine = make(config)(lambda attempt: None)
        assert engine.judge.llm.model == "judge"
        assert engine.self_judged is False
        assert engine.run_dir == tmp_path / "runs"
        assert engine.llm.model == "writer"


def test_offline_tui_factory_keeps_the_dry_judge(tmp_path):
    config = Config(model="writer", log_dir=tmp_path)
    engine = make_workbench(config, offline=True)(lambda attempt: None)
    assert engine.judge.llm.is_dry_run is True
    assert engine.self_judged is False
