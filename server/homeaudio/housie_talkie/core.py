import logging
import os
import time

from homeaudio.audio.sound import track_length
from homeaudio.audio.mpd import mpd_connection
from homeaudio.audio.settings import Feature, HousieTalkieSettings, SnapcastSettings, MpdSettings
from homeaudio.audio.snapcast import snapserver_manager_for_env, PlayerScope
from homeaudio.audio.sound_effects import SoundEffectSelector
from homeaudio.housie_talkie.models import *
from homeaudio.audio.snapserver import Client, Snapserver

logger = logging.getLogger(__name__)

def play_tts_announcement(request: TtsAnnouncementRequest):
    logger.info(f"Playing TTS announcement '{request.message}' for players {request.player_names}")
    sound_effect_selector = SoundEffectSelector(HousieTalkieSettings().sound_effect_probability)
    playable_request = PlayableRequestBuilder(sound_effect_selector).build_playable_request_for_tts_announcement(request)
    _play_audio_files(playable_request)

def play_voice_announcement(request: VoiceAnnouncementRequest):
    logger.info(f"Playing voice recording announcement '{request.audio_file}' for players {request.player_names}")
    sound_effect_selector = SoundEffectSelector(HousieTalkieSettings().sound_effect_probability)
    playable_request = PlayableRequestBuilder(sound_effect_selector).build_playable_request_for_voice_announcement(request)
    _play_audio_files(playable_request)

def _play_audio_files(request: PlayableRequest):
    snapserver_manager = snapserver_manager_for_env(SnapcastSettings(), Feature.HOUSIE_TALKIE, PlayerScope.REQUESTED, request.player_names)
    snapserver_manager.set_volumes(request.usecase.name.lower())

    def play():
        try:
            mpd_settings = MpdSettings()
            with mpd_connection(mpd_settings) as alarm_player:
                alarm_player.set_volume(mpd_settings.volumes[request.usecase.name.lower()])
                # If an alarm or notification is already playing, play it afterwards
                alarm_player.play_next(request.audio_files)
                time.sleep(sum(track_length(f) for f in request.audio_files))
                logger.info("Finished playing files")
        except Exception:
            logger.exception(f"Error playing announcement audio file(s) {request.audio_files}")

    request.scene.around_announcement(play, snapserver_manager.scoped_player_areas())

def list_sound_effects()-> list[str]:
        return ["none", "random"] + sorted([os.path.basename(path) for path in SoundEffectSelector(1).get_options_source().get_options()])

def list_clients(snapcast_settings: SnapcastSettings = SnapcastSettings()) -> list[Client]:
    snapserver = Snapserver(snapcast_settings.snapserver_rpc_url)
    return snapserver.connected_clients()









