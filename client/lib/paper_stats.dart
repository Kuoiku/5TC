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

/// Aciertos separados: bloqueo anticipado frente a bloqueo del minuto 3.
({int earlyHits, int earlyN, int minuteHits, int minuteN}) paperLockCounts(Iterable<Map<String, dynamic>> rows) {
  var earlyHits = 0;
  var earlyN = 0;
  var minuteHits = 0;
  var minuteN = 0;
  for (final row in rows) {
    final decision = row['decision']?.toString();
    final outcome = row['outcome']?.toString();
    if ((decision != 'UP' && decision != 'DOWN') || (outcome != 'UP' && outcome != 'DOWN')) continue;
    final elapsed = row['decisionElapsed'] ?? row['decision_elapsed'];
    final second = elapsed is num ? elapsed.toDouble() : double.tryParse('$elapsed');
    final early = row['earlyLock'] == true || (second != null && second < 180);
    if (early) {
      earlyN += 1;
      if (decision == outcome) earlyHits += 1;
    } else {
      minuteN += 1;
      if (decision == outcome) minuteHits += 1;
    }
  }
  return (earlyHits: earlyHits, earlyN: earlyN, minuteHits: minuteHits, minuteN: minuteN);
}

/// P&L en papel: ask del lado bloqueado más $0.01, sumado en todas las decisiones resueltas.
double? paperPnlPerShare(Iterable<Map<String, dynamic>> rows) {
  var pnl = 0.0;
  var bets = 0;
  for (final row in rows) {
    final decision = row['decision']?.toString();
    final outcome = row['outcome']?.toString();
    if ((decision != 'UP' && decision != 'DOWN') || (outcome != 'UP' && outcome != 'DOWN')) continue;
    final raw = decision == 'UP' ? row['ask_up'] : row['ask_down'];
    final ask = raw is num ? raw.toDouble() : double.tryParse('$raw');
    if (ask == null || !ask.isFinite || ask < 0 || ask > 1) continue;
    final cost = ask + 0.01;
    bets += 1;
    pnl += decision == outcome ? 1 - cost : -cost;
  }
  return bets == 0 ? null : pnl;
}

double? paperPrice(dynamic value) {
  if (value == null) return null;
  final parsed = value is num ? value.toDouble() : double.tryParse(value.toString());
  if (parsed == null || !parsed.isFinite || parsed <= 0) return null;
  return parsed;
}
