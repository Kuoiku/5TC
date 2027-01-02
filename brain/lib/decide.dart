import 'dart:math';

const deadlineS = 180;
const windowS = 300;
const defaultCommitS = 180;

String? pagePrice(double? value) {
  if (value == null || !value.isFinite) return null;
  final negative = value < 0;
  final scaled = (value.abs() * 100).round();
  final whole = scaled ~/ 100;
  final frac = (scaled % 100).toString().padLeft(2, '0');
  final digits = whole.toString();
  final buf = StringBuffer();
  for (var i = 0; i < digits.length; i++) {
    final left = digits.length - i;
    buf.write(digits[i]);
    if (left > 1 && left % 3 == 1) buf.write(',');
  }
  return '${negative ? '-' : ''}\$${buf.toString()}.$frac';
}

bool pricesMatch(double? left, double? right) {
  if (left == null || right == null) return false;
  return pagePrice(left) == pagePrice(right);
}

int commitSecond(dynamic raw) {
  final second = raw is int ? raw : int.tryParse('$raw') ?? defaultCommitS;
  return second < deadlineS ? deadlineS : (second > windowS - 1 ? windowS - 1 : second);
}

bool shouldLock(double elapsed, int chosen, bool ready) {
  return elapsed >= deadlineS && elapsed < windowS;
}

double clockElapsed(double now, int windowStart) {
  final elapsed = now - windowStart;
  return elapsed < 0 ? 0 : elapsed;
}

const _earlyBuckets = [
  [60, 90, 0.995, 3.5, 0.98],
  [90, 120, 0.99, 3.0, 0.97],
  [120, 150, 0.98, 2.5, 0.97],
  [150, 180, 0.97, 2.0, 0.97],
];

/// Desviación del modelo del APK, la misma que twapFinalProbability.
double? dartModelSd(double? sigma, double? secsLeft) {
  if (sigma == null || secsLeft == null || !sigma.isFinite || !secsLeft.isFinite) return null;
  if (sigma < 0 || secsLeft < 0 || secsLeft > windowS) return null;
  final step = sigma / sqrt(60);
  if (secsLeft >= 60) return step * sqrt(max(secsLeft, 1e-6));
  final remain = max(1, 60 - max(0, 60 - secsLeft.floor()));
  return step * sqrt(pow(remain, 3) / (3 * 60 * 60));
}

({String? side, double? confidence}) earlyDecision({
  dynamic elapsed,
  dynamic pUp,
  dynamic live,
  dynamic beat,
  dynamic sigma,
  dynamic pMarket,
}) {
  final elapsedN = _finite(elapsed);
  final pUpN = _finite(pUp);
  final liveN = _finite(live);
  final beatN = _finite(beat);
  final sigmaN = _finite(sigma);
  final marketN = _finite(pMarket);
  if (elapsedN == null || pUpN == null || liveN == null || beatN == null || sigmaN == null || marketN == null) {
    return (side: null, confidence: null);
  }
  if (elapsedN < 60 || elapsedN >= deadlineS || liveN <= 0 || beatN <= 0) return (side: null, confidence: null);
  List<num>? bucket;
  for (final item in _earlyBuckets) {
    if (item[0] <= elapsedN && elapsedN < item[1]) bucket = item;
  }
  if (bucket == null) return (side: null, confidence: null);
  final side = pUpN >= 0.5 ? 'UP' : 'DOWN';
  final confidence = confidenceOf(pUpN, side);
  final marketSide = marketN >= 0.5 ? 'UP' : 'DOWN';
  final marketConf = marketSide == 'UP' ? marketN : 1 - marketN;
  if (confidence == null || confidence < bucket[2] || marketSide != side || marketConf < bucket[4]) {
    return (side: null, confidence: null);
  }
  if ((liveN >= beatN) != (side == 'UP')) return (side: null, confidence: null);
  final sd = dartModelSd(sigmaN, windowS - elapsedN);
  if (sd == null || sd <= 0 || (liveN - beatN).abs() / sd < bucket[3]) return (side: null, confidence: null);
  return (side: side, confidence: confidence);
}

({String? side, double? confidence, bool early}) nextLock({
  required dynamic elapsed,
  required bool alreadyLocked,
  dynamic pUp,
  dynamic live,
  dynamic beat,
  dynamic sigma,
  dynamic pMarket,
  String? fallbackSide,
  double? fallbackConfidence,
}) {
  if (alreadyLocked) return (side: null, confidence: null, early: false);
  final early = earlyDecision(elapsed: elapsed, pUp: pUp, live: live, beat: beat, sigma: sigma, pMarket: pMarket);
  if (early.side != null) return (side: early.side, confidence: early.confidence, early: true);
  final elapsedN = _finite(elapsed);
  if (elapsedN != null && shouldLock(elapsedN, deadlineS, true) && (fallbackSide == 'UP' || fallbackSide == 'DOWN')) {
    return (side: fallbackSide, confidence: fallbackConfidence, early: false);
  }
  return (side: null, confidence: null, early: false);
}

double? _finite(dynamic value) {
  if (value == null) return null;
  final number = value is num ? value.toDouble() : double.tryParse('$value');
  if (number == null || !number.isFinite) return null;
  return number;
}

/// Lado público del modelo. side queda null solo si no hay ningún dato usable.
({String? side, double? confidence}) publicModelDecision({
  dynamic pLearned,
  dynamic pMarket,
  dynamic pPhysics,
  dynamic live,
  dynamic beat,
}) {
  final liveN = _finite(live);
  final beatN = _finite(beat);
  final marketN = _finite(pMarket);
  final physicsN = _finite(pPhysics);
  final learnedN = _finite(pLearned);
  if (liveN == null && beatN == null && marketN == null && physicsN == null && learnedN == null) {
    return (side: null, confidence: null);
  }
  var probability = physicsN ?? learnedN ?? marketN;
  if (probability == null && liveN != null && beatN != null) {
    probability = liveN >= beatN ? 0.5 : 0.499999;
  }
  if (probability == null) return (side: null, confidence: null);
  final side = probability >= 0.5 ? 'UP' : 'DOWN';
  return (side: side, confidence: confidenceOf(probability, side));
}

double? confidenceOf(double? pUp, String side) {
  if (pUp == null || !pUp.isFinite) return null;
  if (side == 'UP') return pUp;
  if (side == 'DOWN') return 1 - pUp;
  return null;
}

String publicSide(String? side) => side == 'UP' || side == 'DOWN' ? side! : 'WAIT';

/// Public reading. At window close the desk returns to WAIT immediately.
String readingNow({required int elapsed, required bool locked, required String? decision}) {
  if (elapsed >= windowS) return 'WAIT';
  if (locked && (decision == 'UP' || decision == 'DOWN')) return decision!;
  if (elapsed < deadlineS) return 'WAIT';
  return 'sin dato';
}
