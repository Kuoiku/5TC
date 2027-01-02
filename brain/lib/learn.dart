import 'dart:math';

const targetWindows = 3000;
const minWindows = 200;
const minBets = 40;
const maxStep = 0.04;
const forget = 0.998;
const l2 = 0.03;
const shrinkPrior = 60;
const headlineFee = 0.01;

double clip(double value, double lo, double hi) => max(lo, min(hi, value));

double sigmoid(double z) {
  if (z >= 0) {
    final ez = exp(-z);
    return 1 / (1 + ez);
  }
  final ez = exp(z);
  return ez / (1 + ez);
}

double logit(double p) {
  final q = clip(p, 0.02, 0.98);
  return log(q / (1 - q));
}

double? feeCost(double? ask) {
  if (ask == null || ask < 0 || ask > 1) return null;
  return ask + headlineFee;
}

bool usableAsk(double? ask) => ask != null && ask >= 0.05 && ask <= 0.95;

double? marketProb(Map<String, dynamic> row) {
  final bidUp = _num(row['bid_up']);
  final askUp = _num(row['ask_up']);
  final bidDown = _num(row['bid_down']);
  final askDown = _num(row['ask_down']);
  if (bidUp != null && askUp != null && usableAsk(askUp)) {
    return clip((bidUp + askUp) / 2, 0.02, 0.98);
  }
  if (usableAsk(askUp) && usableAsk(askDown) && askUp! + askDown! > 0) {
    return clip(askUp / (askUp + askDown), 0.02, 0.98);
  }
  if (usableAsk(askUp)) return clip(askUp!, 0.02, 0.98);
  if (bidDown != null && askDown != null && usableAsk(askDown)) {
    return clip(1 - (bidDown + askDown) / 2, 0.02, 0.98);
  }
  return null;
}

bool _openAsk(double? ask) => ask != null && ask > 0 && ask < 1;

double? earlyMarketProb(Map<String, dynamic> row) {
  final bidUp = _num(row['bid_up']);
  final askUp = _num(row['ask_up']);
  final bidDown = _num(row['bid_down']);
  final askDown = _num(row['ask_down']);
  if (bidUp != null && askUp != null && _openAsk(askUp) && bidUp > 0 && bidUp < 1) {
    return clip((bidUp + askUp) / 2, 0.01, 0.99);
  }
  if (_openAsk(askUp) && _openAsk(askDown) && askUp! + askDown! > 0) {
    return clip(askUp / (askUp + askDown), 0.01, 0.99);
  }
  if (_openAsk(askUp)) return clip(askUp!, 0.01, 0.99);
  if (bidDown != null && askDown != null && _openAsk(askDown) && bidDown > 0 && bidDown < 1) {
    return clip(1 - (bidDown + askDown) / 2, 0.01, 0.99);
  }
  return null;
}

double secondsLeft(Map<String, dynamic> row) {
  final start = _num(row['window_start']);
  final recorded = row['recorded_at'];
  if (start == null || recorded == null) return 150;
  final stamp = DateTime.tryParse(recorded.toString().replaceFirst('Z', '+00:00'));
  if (stamp == null) return 150;
  return clip(start + 300 - stamp.millisecondsSinceEpoch / 1000, 0, 300);
}

List<double> features(Map<String, dynamic> row) {
  final market = marketProb(row);
  final pUp = _num(row['p_up']);
  final spot = _num(row['spot']);
  final strike = _num(row['price_to_beat']) ?? _num(row['strike']);
  var distance = 0.0;
  if (spot != null && spot != 0 && strike != null && strike != 0) {
    distance = clip(((spot - strike) / strike) * 100, -5, 5);
  }
  final physics = pUp == null ? 0.5 : clip(pUp, 0.02, 0.98);
  final anchor = market ?? 0.5;
  return [1, logit(physics) - logit(anchor), distance, secondsLeft(row) / 300];
}

const lowConfidence = 0.60;
const nearBeatPct = 0.02;

double? distancePct(Map<String, dynamic> row) {
  final spot = _num(row['spot'] ?? row['live_price']);
  final beat = _num(row['price_to_beat'] ?? row['strike']);
  if (spot != null && beat != null && beat != 0) return ((spot - beat) / beat) * 100;
  final feats = row['features'];
  if (feats is List && feats.length == 4) return _num(feats[2]);
  return null;
}

bool lowConviction(Map<String, dynamic> row) {
  final dist = distancePct(row);
  final near = dist != null && dist.abs() < nearBeatPct;
  final conf = _num(row['confidence']);
  if (conf != null) return conf < lowConfidence || near;
  final pUp = _num(row['p_up']);
  if (pUp != null && (pUp - 0.5).abs() < 0.10) return true;
  var market = marketProb(row) ?? _num(row['market'] ?? row['p_market']);
  if (market != null && (market - 0.5).abs() < 0.10) return true;
  return near;
}

double blendLowConviction(double pUp, double? market, bool low) {
  if (!low) return pUp;
  final anchor = market == null ? 0.5 : clip(market, 0.02, 0.98);
  return clip(0.5 * pUp + 0.5 * anchor, 0.02, 0.98);
}

List<double> blankWeights() => [0, 0, 0, 0];

double shrink(int seen) => seen / (seen + shrinkPrior);

double predict(List<double> weights, List<double> feats, double? market, int seen) {
  final anchor = market == null ? 0.5 : clip(market, 0.02, 0.98);
  var residual = 0.0;
  for (var i = 0; i < weights.length; i++) {
    residual += weights[i] * feats[i];
  }
  return clip(sigmoid(logit(anchor) + shrink(seen) * residual), 0.02, 0.98);
}

List<double> update(List<double> weights, List<double> feats, double? market, double outcomeUp, int seen) {
  final p = predict(weights, feats, market, seen);
  final error = p - outcomeUp;
  final rate = 0.06 / (1 + seen / 80);
  final next = <double>[];
  for (var i = 0; i < weights.length; i++) {
    final faded = weights[i] * forget;
    final step = clip(rate * (error * feats[i] + l2 * faded), -maxStep, maxStep);
    next.add(faded - step);
  }
  return next;
}

List<double> adjustAfterResult(
  List<double> weights,
  List<double> feats,
  double? market,
  double outcomeUp,
  int seen,
  String verdict,
) {
  if (verdict == 'luck' || verdict.startsWith('abstain')) return List<double>.from(weights);
  final updated = update(weights, feats, market, outcomeUp, seen);
  if (verdict != 'loss') return updated;
  return update(updated, feats, market, outcomeUp, seen + 1);
}

double edgeMin(int seen) {
  final progress = min(max(seen, 0), targetWindows) / targetWindows;
  return 0.04 + 0.06 * (1 - progress);
}

String? sideIfEdge(double? pUp, double? askUp, double? askDown, int seen) {
  if (pUp == null) return null;
  final need = edgeMin(seen);
  final costUp = usableAsk(askUp) ? feeCost(askUp) : null;
  final costDown = usableAsk(askDown) ? feeCost(askDown) : null;
  final edgeUp = costUp == null ? null : pUp - costUp;
  final edgeDown = costDown == null ? null : (1 - pUp) - costDown;
  if (edgeUp != null && edgeUp >= need && (edgeDown == null || edgeUp >= edgeDown)) return 'UP';
  if (edgeDown != null && edgeDown >= need) return 'DOWN';
  return null;
}

double? betPnl(String side, String outcome, double? askUp, double? askDown) {
  final ask = side == 'UP' ? askUp : askDown;
  if (!usableAsk(ask)) return null;
  final cost = feeCost(ask);
  if (cost == null) return null;
  return side == outcome ? 1 - cost : -cost;
}

double? _num(dynamic value) {
  if (value == null) return null;
  final number = value is num ? value.toDouble() : double.tryParse(value.toString());
  if (number == null || !number.isFinite) return null;
  return number;
}
