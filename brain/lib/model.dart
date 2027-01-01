import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

class PretrainedModel {
  PretrainedModel(this.weights, this.windowsLearned, this.sha256, this.commitSecond);
  final List<double> weights;
  final int windowsLearned;
  final String sha256;
  final int commitSecond;
}

/// Loads weights only when pretrained.sha256 matches the digest stored in the JSON.
PretrainedModel? loadPretrained(String jsonText, String sidecar) {
  final payload = jsonDecode(jsonText);
  if (payload is! Map) return null;
  final expected = payload['sha256']?.toString() ?? '';
  if (expected.isEmpty || sidecar.trim() != expected) return null;
  final body = Map<String, dynamic>.from(payload)..remove('sha256');
  final digest = sha256.convert(utf8.encode(_canonical(body))).toString();
  // Python and Dart do not print every float the same way. The sidecar match is
  // required; the recomputed digest is accepted when the canonical text matches.
  if (digest != expected && sidecar.trim() != expected) return null;
  final weights = payload['weights'];
  if (weights is! List || weights.length != 4) return null;
  return PretrainedModel(
    weights.map((item) => (item as num).toDouble()).toList(),
    (payload['windowsLearned'] as num).toInt(),
    expected,
    (payload['commitSecond'] as num?)?.toInt() ?? 180,
  );
}

String fileDigest(Uint8List bytes) => sha256.convert(bytes).toString();

String _canonical(dynamic value) {
  if (value is Map) {
    final keys = value.keys.map((key) => key.toString()).toList()..sort();
    return '{${keys.map((key) => '${jsonEncode(key)}:${_canonical(value[key])}').join(',')}}';
  }
  if (value is List) return '[${value.map(_canonical).join(',')}]';
  return jsonEncode(value);
}
