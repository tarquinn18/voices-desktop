from collections import deque
from pathlib import Path

import numpy as np
import sherpa_onnx
from livekit import rtc

RATE = 48_000
BLOCK = 960
ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / 'artifacts' / 'voices-models'
if not MODELS.exists() and (ROOT.parent / 'server' / 'index.ts').is_file():
    MODELS = ROOT.parent / 'artifacts' / 'voices-models'
NOISE_MODES = ('GTCRN', 'DPDFNet', 'RNNoise')


class SpeechFilter:
    def __init__(self, mode):
        configs = {
            'GTCRN': ('gtcrn', 'gtcrn_simple.onnx', sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig),
            'DPDFNet': ('dpdfnet', 'dpdfnet_baseline.onnx', sherpa_onnx.OfflineSpeechDenoiserDpdfNetModelConfig),
        }
        field, filename, config_type = configs[mode]
        path = MODELS / filename
        if not path.is_file():
            raise FileNotFoundError(f'Отсутствует модель {filename}')
        model = sherpa_onnx.OfflineSpeechDenoiserModelConfig(
            **{field: config_type(model=str(path))}, num_threads=1, provider='cpu',
        )
        config = sherpa_onnx.OnlineSpeechDenoiserConfig(model=model)
        if not config.validate():
            raise RuntimeError(f'Не удалось настроить {mode}')
        self.engine = sherpa_onnx.OnlineSpeechDenoiser(config)
        self.resampler = rtc.AudioResampler(self.engine.sample_rate, RATE, quality=rtc.AudioResamplerQuality.LOW)
        self.pending = np.zeros(0, dtype=np.float32)

    def process(self, voice):
        result = self.engine(np.ascontiguousarray(voice, dtype=np.float32), RATE)
        samples = np.asarray(result.samples, dtype=np.float32)
        if samples.size:
            pcm = np.rint(np.clip(samples, -1, 32767 / 32768) * 32768).astype(np.int16)
            frames = self.resampler.push(bytearray(pcm.tobytes()))
            if frames:
                blocks = [np.frombuffer(frame.data, dtype=np.int16).astype(np.float32) / 32768 for frame in frames]
                self.pending = np.concatenate((self.pending, *blocks))
        if self.pending.size < BLOCK:
            return None
        block, self.pending = self.pending[:BLOCK], self.pending[BLOCK:]
        return block


class RnnoiseFilter:
    def __init__(self):
        from pyrnnoise import RNNoise

        self.engine = RNNoise(sample_rate=RATE)

    def process(self, voice):
        pcm = np.rint(np.clip(voice, -1, 32767 / 32768) * 32768).astype(np.int16)
        frames = [frame.reshape(-1) for _, frame in self.engine.denoise_chunk(pcm[None, :])]
        if not frames:
            return None
        return np.concatenate(frames).astype(np.float32) / 32768


def create_filter(mode):
    return RnnoiseFilter() if mode == 'RNNoise' else SpeechFilter(mode)


def mix_tracks(tracks, voice_filter, music_owners):
    voice = np.zeros(BLOCK, dtype=np.float32)
    direct = np.zeros((BLOCK, 2), dtype=np.float32)
    for participant, is_microphone, frames in tracks:
        frame = frames.popleft() if frames else None
        if frame is None:
            continue
        if not voice_filter or music_owners is None or not is_microphone or participant in music_owners:
            direct += frame
        else:
            voice += frame.mean(axis=1)
    if voice_filter and music_owners is not None:
        try:
            filtered = voice_filter.process(np.clip(voice, -1, 1))
        except Exception as error:
            direct += voice[:, None]
            return np.clip(direct, -1, 1), error
        direct += (voice if filtered is None else filtered)[:, None]
    return np.clip(direct, -1, 1), None


def track_buffer():
    return deque(maxlen=6)
