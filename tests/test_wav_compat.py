"""Exercise the shipped WAV decoder without models, a sound card or network peers."""
import io
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import lan_audio
import numpy as np
import soundfile as sf


def encode(subtype, channels=1, rate=8000, frames=1600, container='WAV'):
    signal = np.sin(np.arange(frames) * (440 * 2 * np.pi / rate)) * .6
    if channels == 2:
        signal = np.column_stack((signal, -signal / 2))
    wav = io.BytesIO()
    sf.write(wav, signal, rate, format=container, subtype=subtype)
    return wav.getvalue()


class WavCompatibilityTests(unittest.TestCase):
    def test_pcm_does_not_need_soundfile(self):
        wav = encode('PCM_16', channels=2)
        with patch.dict(sys.modules, {'soundfile': None}):
            audio, rate = lan_audio.decode_wav(wav)
        self.assertEqual((audio.shape, rate), ((1600, 2), 8000))
        self.assertGreater(np.abs(audio).max(), .5)

    def test_handbuilt_stereo_float_and_odd_metadata_chunk(self):
        # Construct independently of libsndfile, including RIFF alignment padding.
        fmt = struct.pack('<HHIIHH', 3, 2, 44100, 44100 * 8, 8, 32)
        samples = struct.pack('<4f', -.5, .25, .75, -1)
        body = (b'WAVEJUNK' + struct.pack('<I', 3) + b'abc\0' +
                b'fmt ' + struct.pack('<I', len(fmt)) + fmt +
                b'data' + struct.pack('<I', len(samples)) + samples)
        audio, rate = lan_audio.decode_wav(b'RIFF' + struct.pack('<I', len(body)) + body)
        self.assertEqual(rate, 44100)
        np.testing.assert_array_equal(audio, [[-.5, .25], [.75, -1]])

    def test_matches_legacy_decoder_including_padding_and_stereo_order(self):
        for subtype in ('FLOAT', 'DOUBLE', 'IMA_ADPCM', 'MS_ADPCM', 'ALAW', 'ULAW'):
            for channels in (1, 2):
                with self.subTest(subtype=subtype, channels=channels):
                    wav = encode(subtype, channels, rate=22050)
                    expected, rate = sf.read(io.BytesIO(wav), dtype='float32', always_2d=True)
                    actual, actual_rate = lan_audio.decode_wav(wav)
                    self.assertEqual(actual_rate, rate)
                    self.assertEqual(actual.dtype, np.float32)
                    self.assertTrue(actual.flags.c_contiguous)
                    self.assertEqual(actual.shape[1], channels)
                    self.assertGreater(np.abs(actual).max(), .4)
                    np.testing.assert_array_equal(actual, expected)

    def test_extended_wave_containers(self):
        for container in ('WAVEX', 'RF64', 'W64'):
            with self.subTest(container=container):
                raw = encode('FLOAT', channels=2, container=container)
                audio, rate = lan_audio.decode_wav(raw)
                self.assertEqual((audio.shape, rate), ((1600, 2), 8000))

    def test_nonseekable_compressed_wav(self):
        for subtype in ('GSM610', 'G721_32', 'NMS_ADPCM_16', 'NMS_ADPCM_24', 'NMS_ADPCM_32'):
            if not sf.check_format('WAV', subtype):
                continue
            with self.subTest(subtype=subtype):
                audio, rate = lan_audio.decode_wav(encode(subtype))
                self.assertEqual((rate, audio.shape[1]), (8000, 1))
                self.assertGreaterEqual(len(audio), 1600)
                self.assertGreater(np.abs(audio).max(), .1)

    def test_reject_corruption_non_wav_and_missing_decoder(self):
        wav = encode('IMA_ADPCM')
        with self.assertRaisesRegex(ValueError, '不完整'):
            lan_audio.decode_wav(wav[:-1])
        with self.assertRaises(ValueError):
            lan_audio.decode_wav(b'RIFF\x04\0\0\0WAVE')
        with self.assertRaises(ValueError):
            lan_audio.decode_wav(encode('PCM_16', container='FLAC'))
        with patch.dict(sys.modules, {'soundfile': None}):
            with self.assertRaisesRegex(RuntimeError, '完整解压'):
                lan_audio.decode_wav(wav)

    def test_limits_before_decoding(self):
        wav = encode('FLOAT')
        with patch.object(lan_audio, 'MAX_AUDIO', len(wav) - 1):
            with self.assertRaisesRegex(ValueError, '32 MiB'):
                lan_audio.decode_wav(wav)
        with patch.object(sf.SoundFile, 'read', side_effect=AssertionError('premature read')):
            with self.assertRaisesRegex(ValueError, '10 分钟'):
                lan_audio.decode_wav(encode('FLOAT', rate=10, frames=6001))
        with patch.object(sf, 'SoundFile') as decoder:
            header = decoder.return_value.__enter__.return_value
            header.format, header.samplerate = 'WAV', 192000
            header.channels, header.frames = 8, 192000 * 120
            with self.assertRaisesRegex(ValueError, '512 MiB'):
                lan_audio.decode_wav(wav)
            header.read.assert_not_called()

    def test_receiver_playback_over_loopback(self):
        import gc
        import sounddevice
        # Collect any closed Tk windows from earlier tests on the main thread,
        # before a receiver thread allocates the mock audio stream.
        gc.collect()
        receiver = lan_audio.Receiver('127.0.0.1', 0, 'wav-test', output_device=7)
        receiver.start()
        self.addCleanup(receiver.stop)
        for subtype in ('PCM_16', 'FLOAT', 'IMA_ADPCM', 'MS_ADPCM'):
            with self.subTest(subtype=subtype), patch.object(sounddevice, 'OutputStream') as output:
                wav = encode(subtype, channels=2, rate=16000, frames=4200)
                expected, _ = sf.read(io.BytesIO(wav), dtype='float32', always_2d=True)
                lan_audio.send_audio('127.0.0.1', receiver.port, 'wav-test', wav)
                output.assert_called_once_with(samplerate=16000, channels=2, dtype='float32', device=7)
                calls = output.return_value.__enter__.return_value.write.call_args_list
                self.assertGreater(len(calls), 1)
                np.testing.assert_array_equal(np.concatenate([c.args[0] for c in calls]), expected)


if __name__ == '__main__':
    unittest.main()
