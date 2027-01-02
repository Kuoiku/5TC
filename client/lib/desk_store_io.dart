import 'dart:convert';
import 'dart:io';

import 'package:path_provider/path_provider.dart';

Directory? _root;

Future<Directory> deskRoot() async {
  if (_root != null) return _root!;
  final docs = await getApplicationDocumentsDirectory();
  final dir = Directory('${docs.path}/5tc');
  await dir.create(recursive: true);
  _root = dir;
  return dir;
}

Future<File> _storeFile() async {
  final root = await deskRoot();
  return File('${root.path}/store.json');
}

Future<Map<String, dynamic>> loadDeskStore() async {
  try {
    final file = await _storeFile();
    if (!await file.exists()) return {};
    final decoded = jsonDecode(await file.readAsString());
    if (decoded is Map) return Map<String, dynamic>.from(decoded);
  } catch (_) {}
  return {};
}

Future<void> saveDeskStore(Map<String, dynamic> payload) async {
  final file = await _storeFile();
  final tmp = File('${file.path}.tmp');
  await tmp.writeAsString(jsonEncode(payload), flush: true);
  if (await file.exists()) await file.delete();
  await tmp.rename(file.path);
}
