package com.fivetc.five_tc

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.embedding.engine.FlutterEngineCache
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    override fun getCachedEngineId(): String? {
        return if (FlutterEngineCache.getInstance().contains(CollectorService.ENGINE_ID)) {
            CollectorService.ENGINE_ID
        } else {
            null
        }
    }

    override fun shouldDestroyEngineWithHost(): Boolean {
        return !BackgroundPrefs.enabled(this)
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "5tc/background")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "isEnabled" -> result.success(BackgroundPrefs.enabled(this))
                    "setEnabled" -> {
                        val enabled = call.argument<Boolean>("enabled") ?: false
                        BackgroundPrefs.setEnabled(this, enabled)
                        if (enabled) {
                            askNotificationPermission()
                            askBatteryExemption()
                            CollectorService.start(this)
                        } else {
                            CollectorService.stop(this)
                        }
                        result.success(true)
                    }
                    else -> result.notImplemented()
                }
            }
    }

    private fun askNotificationPermission() {
        if (Build.VERSION.SDK_INT < 33) return
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) return
        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 27)
    }

    private fun askBatteryExemption() {
        val manager = getSystemService(POWER_SERVICE) as PowerManager
        if (manager.isIgnoringBatteryOptimizations(packageName)) return
        val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
        intent.data = Uri.parse("package:$packageName")
        startActivity(intent)
    }
}
