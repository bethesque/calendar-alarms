from fastapi import FastAPI
from fastapi.testclient import TestClient

from homeaudio.audio.settings import MainSettings
from homeaudio.housie_talkie import tts_api


def make_client(monkeypatch, enabled: bool):
    monkeypatch.setattr(tts_api, "MainSettings", lambda: MainSettings(enabled=enabled))
    calls = []
    monkeypatch.setattr(tts_api, "play_tts_announcement", calls.append)
    monkeypatch.setattr(tts_api, "scene_for_env", lambda: None)
    app = FastAPI()
    app.include_router(tts_api.TtsRoutes().router, prefix="/tts")
    return TestClient(app), calls


def test_index_returns_503_and_does_not_play_when_disabled(monkeypatch):
    client, calls = make_client(monkeypatch, enabled=False)

    response = client.post("/tts", json={"message": "Dinner is ready"})

    assert response.status_code == 503
    assert calls == []


def test_index_plays_when_enabled(monkeypatch):
    client, calls = make_client(monkeypatch, enabled=True)

    response = client.post("/tts", json={"message": "Dinner is ready"})

    assert response.status_code == 202
