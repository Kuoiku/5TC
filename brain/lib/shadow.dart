import 'dart:math';

double normCdf(double z) {
  final t = 1 / (1 + 0.2316419 * z.abs());
  final d = 0.3989423 * exp(-z * z / 2);
  final p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))));
  return z > 0 ? 1 - p : p;
}

/// P(final 60 s TWAP >= price to beat), using the public TWAP path.
double? twapFinalProbability({
  required double? price,
  required double? strike,
  required double? sigma1m,
  required double? secsLeft,
  required double? observedSum,
  required int observedN,
}) {
  if (price == null || strike == null || sigma1m == null || secsLeft == null) return null;
  if (price <= 0 || strike <= 0 || sigma1m < 0 || secsLeft < 0 || secsLeft > 300) return null;
  final step = sigma1m / sqrt(60);
  if (secsLeft >= 60 || observedN <= 0 || observedSum == null) {
    final sd = step * sqrt(max(secsLeft, 1e-6));
    return normCdf((price - strike) / max(sd, 1e-9));
  }
  final fixed = min(60, max(0, 60 - secsLeft.floor()));
  final knownAvg = observedSum / observedN;
  final remain = max(1, 60 - fixed);
  final mean = (knownAvg * fixed + price * remain) / 60;
  final sd = step * sqrt(pow(remain, 3) / (3 * 60 * 60));
  return normCdf((mean - strike) / max(sd, 1e-9));
}

Map<String, dynamic> crossHorizon(double? p5, double? p15, double? p1h) {
  final notes = <String>[];
  String? side;
  if (p5 == null) {
    return {'side': null, 'note': 'Falta el libro de 5 minutos.', 'gap': null};
  }
  if (p15 != null && (p5 - p15).abs() >= 0.12) {
    notes.add('5m y 15m discrepan ${(p5 - p15).abs().toStringAsFixed(2)}');
  }
  if (p1h != null && (p5 - p1h).abs() >= 0.15) {
    notes.add('5m y 1h discrepan ${(p5 - p1h).abs().toStringAsFixed(2)}');
  }
  final anchor = p15 ?? p1h;
  if (anchor != null && p5 >= 0.5 && anchor < 0.42) {
    side = 'DOWN';
    notes.add('el horizonte largo no confirma el UP de 5m');
  } else if (anchor != null && p5 < 0.5 && anchor > 0.58) {
    side = 'UP';
    notes.add('el horizonte largo no confirma el DOWN de 5m');
  }
  return {
    'side': side,
    'note': notes.isEmpty ? 'Los horizontes 5m, 15m y 1h no muestran una discrepancia grande.' : notes.join('; '),
    'gap': anchor == null ? null : p5 - anchor,
    'p15': p15,
    'p1h': p1h,
  };
}
