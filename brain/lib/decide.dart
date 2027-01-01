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
  if (elapsed < deadlineS || elapsed >= windowS) return false;
  if (ready && elapsed >= commitSecond(chosen)) return true;
  return elapsed >= windowS - 1;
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
  if (elapsed >= windowS || elapsed < deadlineS || !locked) return 'WAIT';
  return publicSide(decision);
}
