import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import 'background.dart';
import 'desk_host.dart';
import 'desk_view.dart';
import 'live.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const FiveTcApp());
}

class FiveTcApp extends StatelessWidget {
  const FiveTcApp({super.key});

  @override
  Widget build(BuildContext context) {
    return const MaterialApp(
      title: '5TC',
      debugShowCheckedModeBanner: false,
      home: DeskShell(),
    );
  }
}

class DeskShell extends StatefulWidget {
  const DeskShell({super.key});

  @override
  State<DeskShell> createState() => _DeskShellState();
}

class _DeskShellState extends State<DeskShell> with WidgetsBindingObserver {
  String? _url;
  String? _error;
  Timer? _timer;
  Timer? _lockTimer;
  final LiveDesk _desk = LiveDesk();
  bool _foreground = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _start();
  }

  bool get _collecting => _foreground || _desk.backgroundOn;

  void _syncTimers() {
    _timer?.cancel();
    _lockTimer?.cancel();
    _timer = null;
    _lockTimer = null;
    if (!_collecting) return;
    _timer = Timer.periodic(const Duration(seconds: 2), (_) {
      _desk.refresh().catchError((_) {});
    });
    _lockTimer = Timer.periodic(const Duration(milliseconds: 100), (_) {
      _desk.lockFromClock().catchError((_) {});
    });
  }

  Future<void> _start() async {
    try {
      final model = await rootBundle.loadString('assets/pretrained.json');
      final sidecar = await rootBundle.loadString('assets/pretrained.sha256');
      await _desk.loadModel(model, sidecar);
      if (_desk.backgroundOn) await setNativeBackground(true);
      bindDesk(_desk);
      final url = await startDeskHost();
      _syncTimers();
      await _desk.refresh();
      if (mounted) setState(() => _url = url);
    } catch (error) {
      if (mounted) setState(() => _error = 'No se pudo iniciar la mesa: $error');
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed || state == AppLifecycleState.inactive;
    if (state == AppLifecycleState.paused || state == AppLifecycleState.hidden || state == AppLifecycleState.detached) {
      _foreground = false;
    }
    if (state == AppLifecycleState.resumed) _foreground = true;
    _syncTimers();
    if (_collecting) _desk.refresh().catchError((_) {});
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    _lockTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_error != null) {
      return Scaffold(backgroundColor: const Color(0xFF030712), body: Center(child: Text(_error!, style: const TextStyle(color: Colors.white))));
    }
    if (_url == null || _url!.isEmpty) {
      return const Scaffold(backgroundColor: Color(0xFF030712), body: SizedBox.shrink());
    }
    return Scaffold(
      backgroundColor: const Color(0xFF030712),
      body: SafeArea(child: DeskView(url: _url!)),
    );
  }
}
