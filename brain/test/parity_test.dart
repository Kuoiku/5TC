import 'dart:convert';
import 'dart:io';

import 'package:five_tc_brain/decide.dart';
import 'package:five_tc_brain/learn.dart';
import 'package:test/test.dart';

void main() {
  test('dart matches python decisions within 1e-9', () {
    final rows = jsonDecode(File('test/parity_windows.json').readAsStringSync()) as List;
    expect(rows, isNotEmpty);
    for (final raw in rows) {
      final row = raw as Map<String, dynamic>;
      final weights = (row['weights'] as List).map((item) => (item as num).toDouble()).toList();
      final feats = (row['features'] as List).map((item) => (item as num).toDouble()).toList();
      final p = predict(weights, feats, (row['market'] as num).toDouble(), row['seen'] as int);
      expect((p - (row['pLearned'] as num).toDouble()).abs(), lessThan(1e-9));
      final shadow = sideIfEdge(p, (row['askUp'] as num?)?.toDouble(), (row['askDown'] as num?)?.toDouble(), row['seen'] as int) ?? 'WAIT';
      expect(shadow == 'UP' || shadow == 'DOWN' || shadow == 'WAIT', isTrue);
      if (row['shadow'] != null) expect(shadow, row['shadow']);
      expect(p >= 0.5 ? 'UP' : 'DOWN', row['direction']);
      expect(shouldLock(179, 180, true), row['shouldLock179']);
      expect(shouldLock(180, 180, true), row['shouldLock180']);
      expect(readingNow(elapsed: 300, locked: true, decision: 'UP'), 'WAIT');
      expect(readingNow(elapsed: 179, locked: true, decision: 'UP'), 'UP');
      expect(readingNow(elapsed: 179, locked: false, decision: 'WAIT'), 'WAIT');
      expect(readingNow(elapsed: 180, locked: true, decision: 'UP'), 'UP');
      expect(readingNow(elapsed: 180, locked: true, decision: 'DOWN'), 'DOWN');
      expect(publicModelDecision(pLearned: p, pMarket: row['market'], live: 101, beat: 100).side, p >= 0.5 ? 'UP' : 'DOWN');
    }
    final low = publicModelDecision(pLearned: 0.5012795903410082, pMarket: 0.002, pPhysics: 0.011, live: 47164.31, beat: 47207.73);
    expect(low.side, 'DOWN');
    expect(low.confidence, closeTo(0.989, 1e-12));
    final high = publicModelDecision(pLearned: 0.4987204096589918, pMarket: 0.998, pPhysics: 0.989, live: 47207.73, beat: 47164.31);
    expect(high.side, 'UP');
    expect(high.confidence, closeTo(0.989, 1e-12));
  });

  test('early lock fires only when the side is obvious and never relocks', () {
    final obvious = earlyDecision(elapsed: 90, pUp: 0.0013, live: 46684.69, beat: 46849.69, sigma: 20, pMarket: 0.02);
    expect(obvious.side, 'DOWN');
    expect(obvious.confidence, greaterThanOrEqualTo(0.99));
    expect(earlyDecision(elapsed: 90, pUp: 0.42, live: 46840, beat: 46849.69, sigma: 34.7, pMarket: 0.48).side, isNull);
    final held = nextLock(elapsed: 150, alreadyLocked: true, pUp: 0.8, live: 46930, beat: 46849.69, sigma: 34.7, pMarket: 0.9, fallbackSide: 'UP', fallbackConfidence: 0.8);
    expect(held.side, isNull);
    expect(held.early, isFalse);
    expect(clockElapsed(1800000180.0, 1800000000), 180);
    expect(shouldLock(clockElapsed(1800000179.9, 1800000000), 180, true), isFalse);
    expect(nextLock(elapsed: 180, alreadyLocked: false, pUp: 0.62, live: 46960, beat: 46855, sigma: 40, pMarket: null, fallbackSide: 'UP', fallbackConfidence: 0.62).side, 'UP');
    final rich = {'ask_up': 0.993, 'ask_down': 0.008, 'bid_up': 0.99, 'bid_down': 0.004};
    expect(marketProb(rich), isNull);
    expect(earlyMarketProb(rich), greaterThanOrEqualTo(0.97));
  });

  test('fee is one cent per dollar contract', () {
    expect(feeCost(0.5), closeTo(0.51, 1e-12));
    expect(betPnl('UP', 'UP', 0.5, 0.5), closeTo(0.49, 1e-12));
    expect(betPnl('UP', 'DOWN', 0.5, 0.5), closeTo(-0.51, 1e-12));
  });
}
