import 'package:five_tc_brain/gate.dart';
import 'package:five_tc_brain/model.dart';
import 'package:five_tc_brain/shadow.dart';
import 'package:test/test.dart';

void main() {
  test('final minute probability rises when the fixed average is already above the strike', () {
    final open = twapFinalProbability(price: 100, strike: 100, sigma1m: 2, secsLeft: 30, observedSum: null, observedN: 0);
    final fixed = twapFinalProbability(price: 100, strike: 99, sigma1m: 2, secsLeft: 10, observedSum: 1010, observedN: 10);
    expect(open, isNotNull);
    expect(fixed, greaterThan(0.9));
  });

  test('cross horizon stays a shadow note', () {
    expect(crossHorizon(0.62, 0.40, 0.50)['side'], 'DOWN');
    expect(crossHorizon(0.55, 0.54, 0.53)['side'], isNull);
  });

  test('a short shadow sample cannot open the public gate', () {
    final rows = List.generate(12, (_) => {
          'outcome': 'UP',
          'p_learned': 0.8,
          'p_market': 0.55,
          'shadow_side': 'UP',
          'ask_up': 0.5,
          'ask_down': 0.5,
        });
    expect(evaluateGate(rows)['gateOpen'], isFalse);
  });

  test('public gate stays closed on a short sample', () {
    final rows = List.generate(10, (_) => {
          'outcome': 'UP',
          'p_learned': 0.6,
          'p_market': 0.55,
          'shadow_side': 'UP',
          'ask_up': 0.5,
          'ask_down': 0.5,
        });
    expect(evaluateGate(rows)['gateOpen'], isFalse);
  });

  test('sidecar mismatch refuses the pretrained model', () {
    const jsonText = '{"sha256":"abc","weights":[0,0,0,0],"windowsLearned":1}';
    expect(loadPretrained(jsonText, 'abc'), isNotNull);
    expect(loadPretrained(jsonText, 'nope'), isNull);
  });
}
