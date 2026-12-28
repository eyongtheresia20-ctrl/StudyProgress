import 'dart:async';
import 'dart:io';
import 'package:flutter/services.dart';

import 'voice_recorder.dart';

class _IoVoiceRecorder implements VoiceRecorder {
  static const MethodChannel _channel = MethodChannel('kivora/voice_recorder');

  bool _recording = false;
  Timer? _levelTimer;

  @override
  bool get isSupported => Platform.isAndroid;

  @override
  bool get isRecording => _recording;

  @override
  Future<bool> start({
    String language = 'en',
    void Function(double level)? onLevel,
  }) async {
    if (!isSupported) return false;
    try {
      final started = await _channel.invokeMethod<bool>('start') ?? false;
      if (!started) return false;
      _recording = true;
      _levelTimer?.cancel();
      if (onLevel != null) {
        _levelTimer = Timer.periodic(
          const Duration(milliseconds: 110),
          (_) async {
            if (!_recording) return;
            try {
              final amp = await _channel.invokeMethod<double>('amplitude');
              if (_recording && amp != null) {
                onLevel(amp.clamp(0.08, 1.0));
              }
            } catch (_) {}
          },
        );
      }
      return true;
    } catch (_) {
      _recording = false;
      return false;
    }
  }

  @override
  Future<StoppedRecording> stop() async {
    _levelTimer?.cancel();
    _levelTimer = null;
    if (!_recording) return (clip: null, transcript: '');
    _recording = false;
    try {
      final bytes = await _channel.invokeMethod<Uint8List>('stop');
      if (bytes == null || bytes.isEmpty) {
        return (clip: null, transcript: '');
      }
      return (
        clip: (
          name: 'voice_note.m4a',
          mimeType: 'audio/mp4',
          bytes: bytes.toList(),
        ),
        transcript: '',
      );
    } catch (_) {
      return (clip: null, transcript: '');
    }
  }

  @override
  void dispose() {
    _levelTimer?.cancel();
    _levelTimer = null;
    if (_recording) {
      _recording = false;
      _channel.invokeMethod('stop').catchError((_) {});
    }
  }
}

VoiceRecorder createVoiceRecorderImpl() => _IoVoiceRecorder();
