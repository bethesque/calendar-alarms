from fastapi import FastAPI
from fastapi.testclient import TestClient

from homeaudio.audio.settings import MainSettings
from homeaudio.housie_talkie import voice_api


def make_client(monkeypatch, enabled: bool):
    monkeypatch.setattr(voice_api, "MainSettings", lambda: MainSettings(enabled=enabled))
    calls = []
    monkeypatch.setattr(voice_api, "play_audio_file_as_announcement", calls.append)
    monkeypatch.setattr(voice_api, "scene_for_env", lambda: None)
    app = FastAPI()
    app.include_router(voice_api.VoiceRoutes().router, prefix="/voice")
    return TestClient(app), calls


def test_index_returns_503_and_does_not_play_when_disabled(monkeypatch):
    client, calls = make_client(monkeypatch, enabled=False)

    response = client.post("/voice", files={"audio": ("recording.m4a", b"data")})

    assert response.status_code == 503
    assert calls == []


def test_test_returns_503_and_does_not_play_when_disabled(monkeypatch):
    client, calls = make_client(monkeypatch, enabled=False)

    response = client.post("/voice/test")

    assert response.status_code == 503
    assert calls == []


def test_test_plays_when_enabled(monkeypatch):
    client, calls = make_client(monkeypatch, enabled=True)

    response = client.post("/voice/test")

    assert response.status_code == 202
