/// Compact post-mortem used by the standalone learner. Same verdicts as decide.py.
Map<String, dynamic> postmortem({
  required String side,
  required String outcome,
  required double? pUp,
  required double? pMarket,
}) {
  final predictedUp = pUp == null ? null : pUp >= 0.5;
  final outcomeUp = outcome == 'UP';
  final directionHit = predictedUp != null && predictedUp == outcomeUp;
  final acted = side == 'UP' || side == 'DOWN';
  final won = acted && side == outcome;
  final lost = acted && side != outcome;
  final marketSide = pMarket == null ? null : (pMarket >= 0.5 ? 'UP' : 'DOWN');
  final luck = won && marketSide == outcome && !directionHit;
  final verdict = lost
      ? 'loss'
      : won && luck
          ? 'luck'
          : won
              ? 'win'
              : 'abstain-${directionHit ? 'hit' : 'miss'}';
  return {'verdict': verdict, 'directionHit': directionHit, 'luck': luck};
}
