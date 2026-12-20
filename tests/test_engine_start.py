"""Slow loading of the engines on a new Lambda."""
import sys
import threading
import types

import pytest

from backend.app.errors import Starting
from backend.app.services.intelligence import Intelligence


class Fake:
    cache = None
    fe = types.SimpleNamespace(forecast_all_zones=lambda *a: None)


def engine(monkeypatch, load):
    monkeypatch.setitem(sys.modules, "optimization", types.SimpleNamespace(OptimizationEngine=types.SimpleNamespace(load=load)))
    return Intelligence()


def test_slow_load_asks_to_repeat_and_is_not_started_again(monkeypatch):
    go, calls, fake = threading.Event(), [], Fake()
    i = engine(monkeypatch, lambda: (calls.append(1), go.wait(5), fake)[2])
    i.load_wait = 0.05
    for _ in range(2):
        with pytest.raises(Starting) as e:
            i.opt
    assert e.value.status == 503 and not i.loaded()
    go.set()
    i.load_wait = 5
    assert i.opt is fake and i.loaded() and calls == [1]


def test_failed_load_is_reported_and_tried_again(monkeypatch):
    fake, results = Fake(), [OSError("disk"), None]

    def load():
        if e := results.pop(0):
            raise e
        return fake
    i = engine(monkeypatch, load)
    with pytest.raises(OSError):
        i.opt
    assert i.opt is fake


def test_timer_event_loads_engines(monkeypatch, tmp_path):
    from backend.app import main
    i = engine(monkeypatch, Fake)
    monkeypatch.setattr(main, "create_api", lambda cfg: None)
    h = main.lambda_handler(types.SimpleNamespace(cfg=None, intelligence=i))
    assert h(dict(main.WARM), None) == {"engines_loaded": True} and i.load_wait == 20


def test_timer_matches_the_handler():
    import json
    from pathlib import Path

    from backend.app.main import WARM
    text = (Path(__file__).resolve().parents[1] / "aws/template.yaml").read_text()
    assert text.count(f"Input: '{json.dumps(WARM)}'") == 4
