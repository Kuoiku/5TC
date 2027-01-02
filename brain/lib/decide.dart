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
  if (elapsed >= windowS || elapsed < deadlineS) return 'WAIT';
  if (locked && (decision == 'UP' || decision == 'DOWN')) return decision!;
  return 'sin dato';
}
