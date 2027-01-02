/// Aprendizaje cada 5 ventanas cerradas, con holdout y versiones.
library;

import 'dart:convert';

import 'learn.dart';

const batchSize = 5;
const recentHoldout = 5;

double? _num(dynamic value) {
  if (value == null) return null;
  final number = value is num ? value.toDouble() : double.tryParse(value.toString());
  if (number == null || !number.isFinite) return null;
  return number;
}

List<Map<String, dynamic>> parseHoldout(String raw) {
  final payload = jsonDecode(raw);
  final rows = payload is Map && payload['rows'] is List ? payload['rows'] as List : (payload is List ? payload : const []);
  final out = <Map<String, dynamic>>[];
  for (final item in rows) {
    if (item is! Map) continue;
    final row = Map<String, dynamic>.from(item);
    final feats = row['x'] ?? row['features'];
    final outcome = (row['o'] ?? row['outcome'])?.toString();
    if ((outcome != 'UP' && outcome != 'DOWN') || feats is! List || feats.length != 4) continue;
    final fill = _num(row['f'] ?? row['fillUp']);
    out.add({
      'window_start': row['w'] ?? row['window_start'],
      'outcome': outcome,
      'features': feats.map((value) => (value as num).toDouble()).toList(),
      'market': _num(row['m'] ?? row['market']),
      'p_up': _num(row['p'] ?? row['p_up']),
      'ask_up': fill,
      'ask_down': fill == null ? null : 1 - fill,
      'decision': null,
      'missed': 0,
    });
  }
  return out;
}

List<double>? _features(Map<String, dynamic> row) {
  final raw = row['features'];
  if (raw is List && raw.length == 4) {
    return raw.map((value) => (value as num).toDouble()).toList();
  }
  if (row['p_up'] == null && row['spot'] == null) return null;
  try {
    return features(row);
  } catch (_) {
    return null;
  }
}

double? _market(Map<String, dynamic> row) {
  if (row['market'] != null) return _num(row['market']);
  if (row['p_market'] != null) return _num(row['p_market']);
  return marketProb(row);
}

bool canScore(Map<String, dynamic> row) {
  final outcome = row['outcome']?.toString();
  return (outcome == 'UP' || outcome == 'DOWN') && _features(row) != null;
}

Map<String, dynamic> scoreModel(List<double> weights, int seen, List<Map<String, dynamic>> rows) {
  var hits = 0;
  var n = 0;
  var pnl = 0.0;
  var pnlN = 0;
  for (final row in rows) {
    if (!canScore(row)) continue;
    final pUp = predict(weights, _features(row)!, _market(row), seen);
    final side = pUp >= 0.5 ? 'UP' : 'DOWN';
    n += 1;
    if (side == row['outcome']) hits += 1;
    final ask = _num(side == 'UP' ? row['ask_up'] : row['ask_down']);
    final cost = feeCost(ask);
    if (cost == null) continue;
    pnlN += 1;
    pnl += side == row['outcome'] ? 1 - cost : -cost;
  }
  return {
    'n': n,
    'hits': hits,
    'hitRate': n == 0 ? null : hits / n,
    'pnl': pnlN == 0 ? null : pnl,
    'pnlN': pnlN,
    'pnlMean': pnlN == 0 ? null : pnl / pnlN,
  };
}

Map<String, dynamic> _fit(List<double> weights, int seen, List<Map<String, dynamic>> rows) {
  var next = List<double>.from(weights);
  var count = seen;
  var used = 0;
  for (final row in rows) {
    if (!canScore(row)) continue;
    final feats = _features(row)!;
    final market = _market(row);
    final outcomeUp = row['outcome'] == 'UP' ? 1.0 : 0.0;
    next = update(next, feats, market, outcomeUp, count);
    count += 1;
    final decision = row['decision']?.toString();
    final side = decision == 'UP' || decision == 'DOWN' ? decision! : 'ABSTENERSE';
    var verdict = row['verdict']?.toString();
    if (verdict == null || verdict.isEmpty) {
      verdict = side == 'UP' || side == 'DOWN' ? (side == row['outcome'] ? 'win' : 'loss') : 'abstain-miss';
    }
    next = adjustAfterResult(next, feats, market, outcomeUp, count, verdict);
    used += 1;
  }
  return {'weights': next, 'seen': count, 'used': used};
}

(bool, String) _notWorse(Map<String, dynamic> candidate, Map<String, dynamic> current, String label) {
  final currentN = current['n'] as int? ?? 0;
  final candidateN = candidate['n'] as int? ?? 0;
  if (currentN == 0 || candidateN == 0) return (false, '$label: sin ventanas medibles');
  final candidateHit = (candidate['hitRate'] as num).toDouble();
  final currentHit = (current['hitRate'] as num).toDouble();
  if (candidateHit + 1e-12 < currentHit) {
    return (false, '$label: acierto ${candidateHit.toStringAsFixed(4)} peor que ${currentHit.toStringAsFixed(4)}');
  }
  final currentPnlN = current['pnlN'] as int? ?? 0;
  final candidatePnlN = candidate['pnlN'] as int? ?? 0;
  if (currentPnlN == 0 || candidatePnlN == 0) {
    return (false, '$label: P&L tras \$0.01 sin muestra comparable');
  }
  final candidatePnl = (candidate['pnl'] as num).toDouble();
  final currentPnl = (current['pnl'] as num).toDouble();
  if (candidatePnl + 1e-9 < currentPnl) {
    return (false, '$label: P&L ${candidatePnl.toStringAsFixed(4)} peor que ${currentPnl.toStringAsFixed(4)}');
  }
  return (true, '$label: igual o mejor');
}

Map<String, dynamic> analyzeWindows(List<Map<String, dynamic>> rows, List<double> weights) {
  final hits = <String>[];
  final misses = <String>[];
  const names = ['sesgo', 'fisica-menos-mercado', 'distancia', 'tiempo-restante'];
  for (final row in rows) {
    final outcome = row['outcome']?.toString();
    if (outcome != 'UP' && outcome != 'DOWN') continue;
    final decision = row['decision']?.toString();
    final acted = decision == 'UP' || decision == 'DOWN';
    if (!acted) {
      misses.add('La ventana cerró sin decisión bloqueada.');
      continue;
    }
    if (decision == outcome) {
      hits.add(row['why']?.toString() ?? 'Acierto $decision.');
      continue;
    }
    final feats = _features(row);
    var why = row['why']?.toString();
    if ((why == null || why.isEmpty) && feats != null) {
      final parts = <Map<String, dynamic>>[];
      for (var i = 0; i < names.length; i++) {
        parts.add({'name': names[i], 'value': weights[i] * feats[i]});
      }
      parts.sort((a, b) => (b['value'] as double).abs().compareTo((a['value'] as double).abs()));
      final lead = parts.take(2).map((part) {
        final value = part['value'] as double;
        return '${part['name']} ${value >= 0 ? '+' : ''}${value.toStringAsFixed(3)}';
      }).join(', ');
      why = 'Falló $decision y salió $outcome. Lo que más empujó: $lead.';
    }
    misses.add(why ?? 'Falló $decision y salió $outcome.');
  }
  return {
    'hits': hits.length,
    'misses': misses.length,
    'missNotes': misses.take(8).toList(),
    'hitNotes': hits.take(4).toList(),
  };
}

Map<String, dynamic> runCycle({
  required List<double> weights,
  required int seen,
  required List<Map<String, dynamic>> liveRows,
  required List<Map<String, dynamic>> holdoutRows,
  bool first = false,
}) {
  final closed = liveRows.where((row) => row['outcome'] == 'UP' || row['outcome'] == 'DOWN').toList()
    ..sort((a, b) => ((a['window_start'] ?? a['windowStart'] ?? 0) as num).compareTo((b['window_start'] ?? b['windowStart'] ?? 0) as num));
  final analysis = analyzeWindows(closed, weights);
  final scored = closed.where(canScore).toList();
  final recent = scored.length >= recentHoldout ? scored.sublist(scored.length - recentHoldout) : <Map<String, dynamic>>[];
  final recentIds = recent.map((row) => row['window_start'] ?? row['windowStart']).toSet();
  final train = scored.where((row) => !recentIds.contains(row['window_start'] ?? row['windowStart'])).toList();
  final currentRecent = scoreModel(weights, seen, recent);
  final currentHist = scoreModel(weights, seen, holdoutRows);
  final fitted = _fit(weights, seen, train);
  final candidateWeights = (fitted['weights'] as List).cast<double>();
  final candidateSeen = fitted['seen'] as int;
  final candidateRecent = scoreModel(candidateWeights, candidateSeen, recent);
  final candidateHist = scoreModel(candidateWeights, candidateSeen, holdoutRows);
  final reasons = <String>[];
  var accepted = true;
  if (closed.length < batchSize && !first) {
    accepted = false;
    reasons.add('todavía no hay 5 ventanas cerradas nuevas');
  }
  if (recent.isEmpty) {
    accepted = false;
    reasons.add('holdout reciente insuficiente');
  }
  if (holdoutRows.isEmpty) {
    accepted = false;
    reasons.add('holdout histórico no disponible');
  }
  if (accepted) {
    final recentCheck = _notWorse(candidateRecent, currentRecent, 'holdout reciente');
    final histCheck = _notWorse(candidateHist, currentHist, 'holdout histórico');
    reasons.add(recentCheck.$2);
    reasons.add(histCheck.$2);
    accepted = recentCheck.$1 && histCheck.$1;
  }
  if ((fitted['used'] as int) == 0) {
    accepted = false;
    reasons.add('ninguna ventana del lote tenía rasgos para aprender');
  }
  return {
    'at': DateTime.now().toUtc().toIso8601String(),
    'first': first,
    'windowsAnalyzed': closed.length,
    'trainable': scored.length,
    'trained': accepted ? fitted['used'] : 0,
    'accepted': accepted,
    'reason': reasons.isEmpty ? 'sin comparación' : reasons.join('; '),
    'analysis': analysis,
    'recent': {'current': currentRecent, 'candidate': candidateRecent, 'n': recent.length},
    'historical': {'current': currentHist, 'candidate': candidateHist, 'n': holdoutRows.length},
    'weights': accepted ? candidateWeights : List<double>.from(weights),
    'seen': accepted ? candidateSeen : seen,
    'candidateWeights': candidateWeights,
    'candidateSeen': candidateSeen,
    'previousWeights': List<double>.from(weights),
    'previousSeen': seen,
  };
}

String cycleLine(Map<String, dynamic>? cycle) {
  if (cycle == null) return 'Último ciclo: todavía no hay un ciclo de aprendizaje.';
  final verdict = cycle['accepted'] == true ? 'aceptado' : 'rechazado';
  return 'Último ciclo: ${cycle['at'] ?? 'sin fecha'} · ${cycle['windowsAnalyzed'] ?? 0} ventanas · $verdict · ${cycle['reason'] ?? 'sin motivo'}';
}
