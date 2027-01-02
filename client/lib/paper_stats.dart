/// Acierto en papel: decisión pública UP o DOWN frente al resultado resuelto.
(int hits, int decided) paperHitCounts(Iterable<Map<String, dynamic>> rows) {
  var hits = 0;
  var decided = 0;
  for (final row in rows) {
    final decision = row['decision']?.toString();
    final outcome = row['outcome']?.toString();
    if ((decision == 'UP' || decision == 'DOWN') && (outcome == 'UP' || outcome == 'DOWN')) {
      decided += 1;
      if (decision == outcome) hits += 1;
    }
  }
  return (hits, decided);
}

double? paperPrice(dynamic value) {
  if (value == null) return null;
  final parsed = value is num ? value.toDouble() : double.tryParse(value.toString());
  if (parsed == null || !parsed.isFinite || parsed <= 0) return null;
  return parsed;
}
