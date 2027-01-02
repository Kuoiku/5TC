import 'dart:convert';
import 'dart:io';

import 'desk_store_io.dart';

Future<void> storeBook(int start, int elapsed, Map<String, dynamic> book) async {
  final root = await deskRoot();
  final dir = Directory('${root.path}/books');
  await dir.create(recursive: true);
  final file = File('${dir.path}/$start.jsonl');
  await file.writeAsString(
    '${jsonEncode({'elapsed': elapsed, 'up': book['up'], 'down': book['down']})}\n',
    mode: FileMode.append,
  );
}

Future<void> storeShadow(int start, Map<String, dynamic> payload) async {
  final root = await deskRoot();
  final dir = Directory('${root.path}/shadow');
  await dir.create(recursive: true);
  await File('${dir.path}/$start.json').writeAsString(jsonEncode(payload));
}
