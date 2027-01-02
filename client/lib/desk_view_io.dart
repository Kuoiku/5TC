import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:webview_flutter/webview_flutter.dart';
import 'package:webview_windows/webview_windows.dart';

class DeskView extends StatefulWidget {
  const DeskView({super.key, required this.url});
  final String url;

  @override
  State<DeskView> createState() => _DeskViewState();
}

class _DeskViewState extends State<DeskView> {
  WebViewController? _android;
  final WebviewController _windows = WebviewController();
  bool _windowsReady = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _open();
  }

  Future<void> _open() async {
    try {
      if (Platform.isWindows) {
        await _windows.initialize();
        await _windows.setBackgroundColor(const Color(0xFF030712));
        await _windows.loadUrl(widget.url);
        if (mounted) setState(() => _windowsReady = true);
        return;
      }
      final controller = WebViewController()
        ..setJavaScriptMode(JavaScriptMode.unrestricted)
        ..setBackgroundColor(const Color(0xFF030712))
        ..enableZoom(false)
        ..loadRequest(Uri.parse(widget.url));
      if (mounted) setState(() => _android = controller);
    } catch (error) {
      if (mounted) setState(() => _error = 'No se pudo abrir la mesa: $error');
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_error != null) {
      return Center(child: Text(_error!, style: const TextStyle(color: Color(0xFFE8F4FB))));
    }
    if (Platform.isWindows) {
      if (!_windowsReady) return const SizedBox.shrink();
      return Webview(_windows);
    }
    final controller = _android;
    if (controller == null) return const SizedBox.shrink();
    return WebViewWidget(controller: controller);
  }
}
