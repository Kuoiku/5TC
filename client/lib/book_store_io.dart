import 'dart:convert';
import 'dart:io';

Future<void> storeBook(int start, int elapsed, Map<String, dynamic> book) async {
  final dir = Directory('${Directory.systemTemp.path}/5tc-books');
  await dir.create(recursive: true);
  final file = File('${dir.path}/$start.jsonl');
  await file.writeAsString(
    '${jsonEncode({'elapsed': elapsed, 'up': book['up'], 'down': book['down']})}\n',
    mode: FileMode.append,
  );
}

Future<void> storeShadow(int start, Map<String, dynamic> payload) async {
  final dir = Directory('${Directory.systemTemp.path}/5tc-shadow');
  await dir.create(recursive: true);
  await File('${dir.path}/$start.json').writeAsString(jsonEncode(payload));
}
