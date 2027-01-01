import 'dart:math';

import 'learn.dart';

const targetWindows = 3000;
const minBets = 40;

Map<String, dynamic> evaluateGate(List<Map<String, dynamic>> forecasts) {
  final learned = forecasts.where((row) => row['outcome'] == 'UP' || row['outcome'] == 'DOWN').toList();
  final pnls = <double>[];
  var hits = 0;
  var brier = 0.0;
  var marketBrier = 0.0;
  var marketN = 0;
  final breakEvens = <double>[];
  for (var index = 0; index < learned.length; index++) {
    final row = learned[index];
    final outcomeUp = row['outcome'] == 'UP' ? 1.0 : 0.0;
    final p = (row['p_learned'] as num?)?.toDouble();
    if (p == null) continue;
    brier += (p - outcomeUp) * (p - outcomeUp);
    final market = (row['p_market'] as num?)?.toDouble();
    if (market != null) {
      marketBrier += (market - outcomeUp) * (market - outcomeUp);
      marketN += 1;
    }
    final shadow = row['shadow_side']?.toString();
    if (shadow != 'UP' && shadow != 'DOWN') continue;
    final askUp = (row['ask_up'] as num?)?.toDouble();
    final askDown = (row['ask_down'] as num?)?.toDouble();
    final pnl = betPnl(shadow!, row['outcome'].toString(), askUp, askDown);
    if (pnl == null) continue;
    pnls.add(pnl);
    if (shadow == row['outcome']) hits += 1;
    final ask = shadow == 'UP' ? askUp : askDown;
    final cost = feeCost(ask);
    if (cost != null) breakEvens.add(cost);
  }
  final n = learned.length;
  final recN = pnls.length;
  final hitLo = _wilsonLow(hits, recN);
  final pnlLo = _meanLow(pnls);
  final modelBrier = n == 0 ? null : brier / n;
  final mktBrier = marketN == 0 ? null : marketBrier / marketN;
  final breakEven = breakEvens.isEmpty ? null : breakEvens.reduce((a, b) => a + b) / breakEvens.length;
  final open = n >= targetWindows &&
      recN >= minBets &&
      pnlLo != null &&
      pnlLo > 0 &&
      hitLo != null &&
      breakEven != null &&
      hitLo > breakEven &&
      modelBrier != null &&
      mktBrier != null &&
      modelBrier <= mktBrier;
  return {'n': n, 'recommendedN': recN, 'gateOpen': open, 'pnlLow': pnlLo, 'hitLow': hitLo};
}

double? _wilsonLow(int hits, int n) {
  if (n <= 0) return null;
  const z = 1.96;
  final ph = hits / n;
  final den = 1 + z * z / n;
  final centre = (ph + z * z / (2 * n)) / den;
  final margin = z * sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den;
  return max(0.0, centre - margin);
}

double? _meanLow(List<double> values) {
  if (values.length < 2) return null;
  final mean = values.reduce((a, b) => a + b) / values.length;
  final variance = values.map((v) => (v - mean) * (v - mean)).reduce((a, b) => a + b) / (values.length - 1);
  return mean - 1.96 * sqrt(variance / values.length);
}
