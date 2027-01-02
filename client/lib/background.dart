import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

const _channel = MethodChannel('5tc/background');

Future<void> setNativeBackground(bool enabled) async {
  if (kIsWeb) return;
  try {
    await _channel.invokeMethod('setEnabled', {'enabled': enabled});
  } catch (_) {}
}

Future<bool> nativeBackgroundEnabled() async {
  if (kIsWeb) return false;
  try {
    final value = await _channel.invokeMethod('isEnabled');
    return value == true;
  } catch (_) {
    return false;
  }
}

String backgroundPlatform() {
  if (kIsWeb) return 'web';
  switch (defaultTargetPlatform) {
    case TargetPlatform.android:
      return 'android';
    case TargetPlatform.windows:
      return 'windows';
    default:
      return 'web';
  }
}
