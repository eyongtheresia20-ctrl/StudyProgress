package com.studyprogress.study_progress

import android.Manifest
import android.content.pm.PackageManager
import android.media.MediaRecorder
import android.os.Build
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.File

class MainActivity : FlutterActivity() {
    companion object {
        private const val VOICE_CHANNEL = "kivora/voice_recorder"
        private const val REQ_RECORD_AUDIO = 9412
    }

    private var recorder: MediaRecorder? = null
    private var outputFile: File? = null
    private var pendingStartResult: MethodChannel.Result? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)

        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, VOICE_CHANNEL)
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "start" -> handleStartRecording(result)
                    "amplitude" -> {
                        val amp = try {
                            val maxAmp = recorder?.maxAmplitude ?: 0
                            (maxAmp.toDouble() / 32767.0).coerceIn(0.05, 1.0)
                        } catch (_: Exception) {
                            0.12
                        }
                        result.success(amp)
                    }
                    "stop" -> handleStopRecording(result)
                    else -> result.notImplemented()
                }
            }
    }

    private fun handleStartRecording(result: MethodChannel.Result) {
        val granted = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED

        if (!granted) {
            pendingStartResult = result
            ActivityCompat.requestPermissions(
                this,
                arrayOf(Manifest.permission.RECORD_AUDIO),
                REQ_RECORD_AUDIO
            )
            return
        }
        result.success(startMediaRecorder())
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_RECORD_AUDIO) {
            val res = pendingStartResult
            pendingStartResult = null
            val granted = grantResults.isNotEmpty() &&
                grantResults[0] == PackageManager.PERMISSION_GRANTED
            res?.success(if (granted) startMediaRecorder() else false)
        }
    }

    private fun startMediaRecorder(): Boolean {
        stopAndReleaseRecorder()
        return try {
            val file = File(cacheDir, "kivora_voice_${System.currentTimeMillis()}.m4a")
            outputFile = file
            val mr = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                MediaRecorder(this)
            } else {
                @Suppress("DEPRECATION")
                MediaRecorder()
            }
            mr.setAudioSource(MediaRecorder.AudioSource.MIC)
            mr.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            mr.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            mr.setAudioSamplingRate(44100)
            mr.setAudioEncodingBitRate(96000)
            mr.setOutputFile(file.absolutePath)
            mr.prepare()
            mr.start()
            recorder = mr
            true
        } catch (_: Exception) {
            stopAndReleaseRecorder()
            false
        }
    }

    private fun handleStopRecording(result: MethodChannel.Result) {
        val file = outputFile
        stopAndReleaseRecorder()
        val bytes = try {
            if (file != null && file.exists() && file.length() > 0) {
                val data = file.readBytes()
                file.delete()
                data
            } else {
                null
            }
        } catch (_: Exception) {
            null
        }
        outputFile = null
        result.success(bytes)
    }

    private fun stopAndReleaseRecorder() {
        try {
            recorder?.stop()
        } catch (_: Exception) {
        }
        try {
            recorder?.reset()
            recorder?.release()
        } catch (_: Exception) {
        }
        recorder = null
    }

    override fun onDestroy() {
        stopAndReleaseRecorder()
        super.onDestroy()
    }
}
