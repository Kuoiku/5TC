import 'dart:convert';
import 'dart:math';

import 'book_store.dart';
import 'desk_store.dart';
import 'paper_stats.dart';
import 'poly_prices.dart';

import 'package:five_tc_brain/decide.dart';
import 'package:five_tc_brain/gate.dart';
import 'package:five_tc_brain/learn.dart';
import 'package:five_tc_brain/learn_cycle.dart';
import 'package:five_tc_brain/model.dart';
import 'package:five_tc_brain/postmortem.dart';
import 'package:five_tc_brain/shadow.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

/// Hosted web reads the collector API. Android and Windows fetch public sources
/// and keep the collector, the lock, the post-mortem and the learner on the device.
class LiveDesk {
  Map<String, dynamic>? desk;
  String? error;
  List<double> weights = blankWeights();
  int seen = 0;
  bool lowConvictionBlend = false;
  bool modelOk = false;
  final List<Map<String, dynamic>> _twap = [];
  final List<Map<String, dynamic>> _resolved = [];
  int? _bookSecond;
  Map<String, dynamic>? _lockSnap;
  bool _clockBusy = false;
  bool _learnBusy = false;
  List<Map<String, dynamic>> holdout = [];
  Map<String, dynamic>? lastCycle;
  List<Map<String, dynamic>> versions = [];
  bool firstCycleDone = false;
  int analyzedThrough = 0;
  bool backgroundOn = false;

  Future<void> loadModel(String jsonText, String sidecar) async {
    final loaded = loadPretrained(jsonText, sidecar);
    if (loaded == null) {
      modelOk = false;
      weights = blankWeights();
      seen = 0;
      return;
    }
    modelOk = true;
    weights = loaded.weights;
    seen = loaded.windowsLearned;
    final prefs = await SharedPreferences.getInstance();
    final store = await loadDeskStore();
    final saved = store['weights'] is List ? jsonEncode(store['weights']) : prefs.getString('learnedWeights');
    final savedSeen = store['seen'] is num ? (store['seen'] as num).toInt() : prefs.getInt('learnedSeen');
    if (saved != null && savedSeen != null && savedSeen >= seen) {
      final parsed = jsonDecode(saved);
      if (parsed is List && parsed.length == 4) {
        weights = parsed.map((item) => (item as num).toDouble()).toList();
        seen = savedSeen;
      }
    }
    lowConvictionBlend = store['lowConvictionBlend'] == true;
    final storedRows = store['resolved'];
    final raw = storedRows is List ? jsonEncode(storedRows) : prefs.getString('resolvedWindows');
    if (raw != null) {
      final parsed = jsonDecode(raw);
      if (parsed is List) {
        _resolved
          ..clear()
          ..addAll(parsed.whereType<Map>().map((item) => Map<String, dynamic>.from(item)));
      }
    }
    firstCycleDone = store['firstCycleDone'] == true;
    analyzedThrough = store['analyzedThrough'] is num ? (store['analyzedThrough'] as num).toInt() : 0;
    backgroundOn = store['background'] == true;
    if (store['lastCycle'] is Map) lastCycle = Map<String, dynamic>.from(store['lastCycle'] as Map);
    if (store['versions'] is List) {
      versions = (store['versions'] as List).whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
    }
    final locks = store['locks'];
    if (locks is Map) {
      for (final entry in locks.entries) {
        final key = entry.key.toString();
        final value = entry.value;
        if (value is bool) await prefs.setBool(key, value);
        if (value is String) await prefs.setString(key, value);
        if (value is int) await prefs.setInt(key, value);
        if (value is double) await prefs.setDouble(key, value);
        if (value is num && value is! int && value is! double) await prefs.setDouble(key, value.toDouble());
      }
    }
    try {
      holdout = parseHoldout(await rootBundle.loadString('assets/holdout.json'));
    } catch (_) {
      holdout = [];
    }
    await persistDesk();
  }

  Future<void> persistDesk() async {
    final prefs = await SharedPreferences.getInstance();
    final locks = <String, dynamic>{};
    for (final key in prefs.getKeys()) {
      if (key.startsWith('lock-') || key == 'windows') locks[key] = prefs.get(key);
    }
    await saveDeskStore({
      'resolved': _resolved,
      'weights': weights,
      'seen': seen,
      'lowConvictionBlend': lowConvictionBlend,
      'firstCycleDone': firstCycleDone,
      'analyzedThrough': analyzedThrough,
      'background': backgroundOn,
      'lastCycle': lastCycle,
      'versions': versions,
      'locks': locks,
      'paper': {
        'resolved': _resolved.length,
        'pnl': paperPnlPerShare(_resolved),
      },
    });
    await prefs.setString('resolvedWindows', jsonEncode(_resolved));
    await prefs.setString('learnedWeights', jsonEncode(weights));
    await prefs.setInt('learnedSeen', seen);
    await prefs.setInt('windows', _resolved.length);
  }

  String learnLine() => cycleLine(lastCycle);

  final Map<int, int> _priceBackfillAt = {};

  Future<void> backfillHistoryPrices() async {
    var changed = false;
    final now = DateTime.now().millisecondsSinceEpoch;
    final recent = _resolved.length <= 12 ? _resolved : _resolved.sublist(_resolved.length - 12);
    for (final row in recent) {
      final start = row['windowStart'];
      if (start is! num) continue;
      final window = start.toInt();
      final missingBeat = paperPrice(row['price_to_beat']) == null;
      final missingFinal = paperPrice(row['final_price']) == null;
      if (!missingBeat && !missingFinal) continue;
      final lastTry = _priceBackfillAt[window];
      if (lastTry != null && now - lastTry < 30000) continue;
      _priceBackfillAt[window] = now;
      final closed = await _poly.closedPrices(window);
      if (missingBeat && closed.$1 != null) {
        row['price_to_beat'] = closed.$1;
        changed = true;
      }
      if (missingFinal && closed.$2 != null) {
        row['final_price'] = closed.$2;
        changed = true;
      }
    }
    if (changed) await persistDesk();
  }

  List<Map<String, dynamic>> resolvedRows() => List<Map<String, dynamic>>.from(_resolved);

  final PolyPrices _poly = PolyPrices();

  Future<(double?, double?)> prices(int start) async {
    final quote = await _poly.read(start);
    return (quote.liveStale ? null : quote.livePrice, quote.priceToBeat);
  }

  Future<void> refresh() async {
    if (kIsWeb) {
      await _fromApi();
      return;
    }
    await _standalone();
  }

  Future<void> _fromApi() async {
    final res = await http.get(Uri.parse('/api/desk')).timeout(const Duration(seconds: 8));
    if (res.statusCode != 200) throw StateError('api');
    desk = jsonDecode(res.body) as Map<String, dynamic>;
    error = null;
  }

  Future<void> _standalone() async {
    final now = DateTime.now().toUtc().millisecondsSinceEpoch ~/ 1000;
    final start = now - (now % 300);
    final elapsed = now - start;
    await _resolvePrevious(start);
    final quote = await _poly.read(start);
    final beat = quote.priceToBeat;
    final live = quote.liveStale ? null : quote.livePrice;
    if (live != null) {
      _twap.add({'t': now, 'p': live});
      _twap.removeWhere((item) => (item['t'] as int) < now - 400);
    }
    final book = await _book(start);
    final askUp = _num(book['up']?['ask']);
    final askDown = _num(book['down']?['ask']);
    final row = {
      'bid_up': book['up']?['bid'],
      'ask_up': askUp,
      'bid_down': book['down']?['bid'],
      'ask_down': askDown,
      'price_to_beat': beat,
      'spot': live,
      'p_up': null,
      'window_start': start,
      'recorded_at': DateTime.now().toUtc().toIso8601String(),
    };
    final market = marketProb(row);
    final earlyMarket = earlyMarketProb(row);
    var p = predict(weights, features(row), market, seen);
    if (lowConvictionBlend) p = blendLowConviction(p, market, lowConviction(row));
    final prefs = await SharedPreferences.getInstance();
    final key = 'lock-$start';
    var decision = prefs.getString('$key-side') ?? 'WAIT';
    var locked = (prefs.getBool(key) ?? false) && (decision == 'UP' || decision == 'DOWN');
    double? confidence = prefs.getDouble('$key-conf');
    final shadow = sideIfEdge(p, askUp, askDown, seen) ?? 'WAIT';
    final secsLeft = max(0, 300 - elapsed).toDouble();
    final recent = _twap.where((item) => (item['t'] as int) > (start + 300 - 60)).toList();
    final observed = recent.fold<double>(0, (total, item) => total + (item['p'] as num).toDouble());
    final pPhysics = twapFinalProbability(
      price: live,
      strike: beat,
      sigma1m: _sigma(),
      secsLeft: secsLeft,
      observedSum: recent.isEmpty ? null : observed,
      observedN: recent.length,
    );
    final picked = publicModelDecision(pLearned: modelOk ? p : null, pMarket: market, pPhysics: pPhysics, live: live, beat: beat);
    final choice = nextLock(
      elapsed: elapsed,
      alreadyLocked: locked,
      pUp: pPhysics,
      live: live,
      beat: beat,
      sigma: _sigma(),
      pMarket: earlyMarket,
      fallbackSide: picked.side,
      fallbackConfidence: picked.confidence,
    );
    _lockSnap = {
      'start': start,
      'pUp': pPhysics,
      'live': live,
      'beat': beat,
      'sigma': _sigma(),
      'market': earlyMarket,
      'side': picked.side,
      'confidence': picked.confidence,
      'shadow': shadow,
      'p': p,
      'askUp': askUp,
      'askDown': askDown,
    };
    if (!locked && choice.side != null) {
      decision = choice.side!;
      confidence = choice.confidence;
      locked = true;
      await prefs.setBool(key, true);
      await prefs.setBool('$key-early', choice.early);
      await prefs.setString('$key-side', decision);
      if (confidence != null) await prefs.setDouble('$key-conf', confidence);
      await prefs.setString('$key-shadow', shadow);
      await prefs.setDouble('$key-p', p);
      if (market != null) await prefs.setDouble('$key-mkt', market);
      if (askUp != null) await prefs.setDouble('$key-ask-up', askUp);
      if (askDown != null) await prefs.setDouble('$key-ask-down', askDown);
      await prefs.setInt('$key-elapsed', elapsed);
      if (beat != null) await prefs.setDouble('$key-beat', beat);
      if (live != null) await prefs.setDouble('$key-live', live);
      await persistDesk();
    }
    if (locked) {
      if (beat != null && prefs.getDouble('$key-beat') == null) await prefs.setDouble('$key-beat', beat);
      if (live != null && prefs.getDouble('$key-live') == null) await prefs.setDouble('$key-live', live);
    }
    if (elapsed >= 180 && elapsed < 300 && _bookSecond != now) {
      _bookSecond = now;
      await _storeBook(start, elapsed, book);
      await _storeShadow(start, elapsed, live, beat, askUp, askDown);
      final lockedElapsed = prefs.getInt('$key-elapsed');
      if (locked && lockedElapsed != null && elapsed >= lockedElapsed + 2 && prefs.getDouble('$key-lat-up') == null) {
        if (askUp != null) await prefs.setDouble('$key-lat-up', askUp);
        if (askDown != null) await prefs.setDouble('$key-lat-down', askDown);
      }
    }
    desk = {
      'livePrice': live,
      'priceToBeat': beat,
      'priceMatch': beat != null && live != null,
      'priceSource': 'TWAP Chainlink de 60 s publicado por Polymarket',
      'decision': readingNow(elapsed: elapsed, locked: locked, decision: decision),
      'confidence': confidence,
      'locked': locked,
      'up': book['up'],
      'down': book['down'],
      'windows': prefs.getInt('windows') ?? _resolved.length,
      'elapsed': elapsed,
    };
    error = modelOk ? null : 'El modelo preentrenado no pasó la comprobación SHA-256. La lectura queda en WAIT.';
  }

  Future<void> lockFromClock() async {
    if (_clockBusy || kIsWeb) return;
    final snap = _lockSnap;
    if (snap == null) return;
    _clockBusy = true;
    try {
      final nowMs = DateTime.now().toUtc().millisecondsSinceEpoch;
      final now = nowMs / 1000.0;
      final start = now.floor() - (now.floor() % 300);
      if (snap['start'] != start) return;
      final elapsed = clockElapsed(now, start);
      if (elapsed >= 300) return;
      final prefs = await SharedPreferences.getInstance();
      final key = 'lock-$start';
      final decision = prefs.getString('$key-side') ?? 'WAIT';
      final locked = (prefs.getBool(key) ?? false) && (decision == 'UP' || decision == 'DOWN');
      final choice = nextLock(
        elapsed: elapsed,
        alreadyLocked: locked,
        pUp: snap['pUp'],
        live: snap['live'],
        beat: snap['beat'],
        sigma: snap['sigma'],
        pMarket: snap['market'],
        fallbackSide: snap['side'] as String?,
        fallbackConfidence: snap['confidence'] is num ? (snap['confidence'] as num).toDouble() : null,
      );
      if (locked || choice.side == null) return;
      await prefs.setBool(key, true);
      await prefs.setBool('$key-early', choice.early);
      await prefs.setString('$key-side', choice.side!);
      if (choice.confidence != null) await prefs.setDouble('$key-conf', choice.confidence!);
      await prefs.setString('$key-shadow', snap['shadow'] as String? ?? 'WAIT');
      if (snap['p'] is num) await prefs.setDouble('$key-p', (snap['p'] as num).toDouble());
      if (snap['market'] is num) await prefs.setDouble('$key-mkt', (snap['market'] as num).toDouble());
      if (snap['askUp'] is num) await prefs.setDouble('$key-ask-up', (snap['askUp'] as num).toDouble());
      if (snap['askDown'] is num) await prefs.setDouble('$key-ask-down', (snap['askDown'] as num).toDouble());
      await prefs.setInt('$key-elapsed', elapsed.floor());
      if (snap['beat'] is num) await prefs.setDouble('$key-beat', (snap['beat'] as num).toDouble());
      if (snap['live'] is num) await prefs.setDouble('$key-live', (snap['live'] as num).toDouble());
      await persistDesk();
    } finally {
      _clockBusy = false;
    }
  }

  Future<void> _resolvePrevious(int currentStart) async {
    final prefs = await SharedPreferences.getInstance();
    final known = <int>{
      for (final row in _resolved)
        if (row['windowStart'] is num) (row['windowStart'] as num).toInt(),
    };
    var cursor = known.isEmpty ? currentStart - 300 : (known.reduce(max) + 300);
    if (cursor > currentStart - 300) cursor = currentStart - 300;
    var budget = 6;
    while (cursor < currentStart && budget > 0) {
      if (!known.contains(cursor)) {
        final done = await _resolveWindow(cursor, prefs);
        if (!done) break;
        known.add(cursor);
        budget -= 1;
      }
      cursor += 300;
    }
    await persistDesk();
    await maybeLearn();
  }

  Future<bool> _resolveWindow(int previous, SharedPreferences prefs) async {
    final key = 'lock-$previous';
    if (prefs.getBool('$key-resolved') == true) return true;
    final locked = prefs.getBool(key) == true;
    final outcome = await _outcome(previous);
    if (outcome == null) return false;
    if (!locked) {
      final closed = await _poly.closedPrices(previous);
      _resolved.add({
        'outcome': outcome,
        'decision': 'ABSTENERSE',
        'missed': true,
        'why': 'Ventana cerrada sin decisión. Resultado $outcome.',
        'windowStart': previous,
        'price_to_beat': closed.$1,
        'final_price': closed.$2,
        'verdict': 'abstain-miss',
      });
      await prefs.setBool('$key-resolved', true);
      return true;
    }
    final shadow = prefs.getString('$key-shadow') ?? 'WAIT';
    final p = prefs.getDouble('$key-p');
    final market = prefs.getDouble('$key-mkt');
    final askUp = prefs.getDouble('$key-ask-up');
    final askDown = prefs.getDouble('$key-ask-down');
    final report = postmortem(side: prefs.getString('$key-side') ?? 'WAIT', outcome: outcome, pUp: p, pMarket: market);
    final closed = await _poly.closedPrices(previous);
    final beat = prefs.getDouble('$key-beat') ?? closed.$1;
    final liveAtDecision = prefs.getDouble('$key-live');
    final finalPrice = closed.$2;
    final row = {
      'bid_up': null,
      'ask_up': askUp,
      'bid_down': null,
      'ask_down': askDown,
      'price_to_beat': beat,
      'spot': liveAtDecision,
      'p_up': p,
      'window_start': previous,
      'recorded_at': DateTime.fromMillisecondsSinceEpoch((previous + (prefs.getInt('$key-elapsed') ?? 180)) * 1000, isUtc: true).toIso8601String(),
    };
    final feats = features(row);
    _resolved.add({
      'outcome': outcome,
      'p_learned': p,
      'p_market': market,
      'shadow_side': shadow,
      'ask_up': askUp,
      'ask_down': askDown,
      'verdict': report['verdict'],
      'latency_ask_up': prefs.getDouble('$key-lat-up'),
      'latency_ask_down': prefs.getDouble('$key-lat-down'),
      'p_twap': prefs.getDouble('$key-ptwap'),
      'twap_side': prefs.getString('$key-twap-side'),
      'cross_side': prefs.getString('$key-cross-side'),
      'p_cross': market,
      'decision': prefs.getString('$key-side') ?? 'WAIT',
      'confidence': prefs.getDouble('$key-conf'),
      'decisionAt': DateTime.fromMillisecondsSinceEpoch((previous + (prefs.getInt('$key-elapsed') ?? 180)) * 1000, isUtc: true).toIso8601String(),
      'decisionElapsed': prefs.getInt('$key-elapsed'),
      'earlyLock': prefs.getBool('$key-early') ?? false,
      'why': (prefs.getBool('$key-early') ?? false)
          ? 'Post-mortem ${report['verdict']}. Resultado $outcome. Bloqueo anticipado a ${_clock(prefs.getInt('$key-elapsed'))}.'
          : 'Post-mortem ${report['verdict']}. Resultado $outcome. Bloqueo en el minuto 3.',
      'windowStart': previous,
      'window_start': previous,
      'price_to_beat': beat,
      'spot': liveAtDecision,
      'p_up': p,
      'features': feats,
      'final_price': finalPrice,
      'missed': false,
    });
    await prefs.setBool('$key-resolved', true);
    return true;
  }

  Future<void> maybeLearn() async {
    if (_learnBusy || kIsWeb) return;
    final closed = _resolved.where((row) => row['outcome'] == 'UP' || row['outcome'] == 'DOWN').toList();
    if (closed.isEmpty) return;
    final fresh = closed.where((row) {
      final start = row['windowStart'] ?? row['window_start'];
      return start is num && start.toInt() > analyzedThrough;
    }).toList();
    if (firstCycleDone && fresh.length < batchSize) return;
    _learnBusy = true;
    try {
      final liveRows = closed.map((row) {
        final copy = Map<String, dynamic>.from(row);
        copy['window_start'] = row['windowStart'] ?? row['window_start'];
        copy['p_market'] = row['p_market'];
        return copy;
      }).toList();
      final result = runCycle(
        weights: weights,
        seen: seen,
        liveRows: liveRows,
        holdoutRows: holdout,
        first: !firstCycleDone,
        blend: lowConvictionBlend,
      );
      if (firstCycleDone) {
        result['windowsAnalyzed'] = fresh.length;
        result['analysis'] = analyzeWindows(
          fresh.map((row) {
            final copy = Map<String, dynamic>.from(row);
            copy['window_start'] = row['windowStart'] ?? row['window_start'];
            return copy;
          }).toList(),
          weights,
        );
      }
      versions.add({
        'at': result['at'],
        'accepted': result['accepted'],
        'weights': result['candidateWeights'],
        'seen': result['candidateSeen'],
        'blend': result['candidateBlend'] == true,
      });
      if (versions.length > 20) versions.removeRange(0, versions.length - 20);
      if (result['accepted'] == true) {
        weights = (result['weights'] as List).map((item) => (item as num).toDouble()).toList();
        seen = result['seen'] as int;
        lowConvictionBlend = result['blend'] == true;
      }
      final stored = Map<String, dynamic>.from(result)
        ..remove('weights')
        ..remove('candidateWeights')
        ..remove('previousWeights');
      lastCycle = stored;
      firstCycleDone = true;
      final starts = closed.map((row) => row['windowStart'] ?? row['window_start']).whereType<num>().map((item) => item.toInt());
      if (starts.isNotEmpty) analyzedThrough = starts.reduce(max);
      await persistDesk();
    } finally {
      _learnBusy = false;
    }
  }

  bool rollbackModel() {
    final accepted = versions.where((item) => item['accepted'] == true).toList();
    if (accepted.length < 2) return false;
    final previous = accepted[accepted.length - 2];
    final saved = previous['weights'];
    if (saved is! List || saved.length != 4) return false;
    weights = saved.map((item) => (item as num).toDouble()).toList();
    seen = previous['seen'] is num ? (previous['seen'] as num).toInt() : seen;
    lowConvictionBlend = previous['blend'] == true;
    persistDesk();
    return true;
  }

  Future<void> _storeBook(int start, int elapsed, Map<String, dynamic> book) async {
    try {
      await storeBook(start, elapsed, book);
    } catch (_) {}
  }

  Future<void> _storeShadow(int start, int elapsed, double? live, double? beat, double? askUp, double? askDown) async {
    final secsLeft = max(0, 300 - elapsed).toDouble();
    final recent = _twap.where((item) => (item['t'] as int) > (start + 300 - 60)).toList();
    final sum = recent.fold<double>(0, (total, item) => total + (item['p'] as num).toDouble());
    final sigma = _sigma();
    final pTwap = twapFinalProbability(
      price: live,
      strike: beat,
      sigma1m: sigma,
      secsLeft: secsLeft,
      observedSum: recent.isEmpty ? null : sum,
      observedN: recent.length,
    );
    final p15 = await _horizon('btc-updown-15m-${_align(900)}');
    final p1h = await _horizon('btc-updown-1h-${_align(3600)}');
    double? p5;
    if (askUp != null && askDown != null && askUp + askDown > 0) {
      p5 = askUp / (askUp + askDown);
    } else if (askUp != null) {
      p5 = askUp;
    } else if (askDown != null) {
      p5 = 1 - askDown;
    }
    final cross = crossHorizon(p5, p15, p1h);
    final twapSide = pTwap == null || askUp == null || askDown == null ? null : (sideIfEdge(pTwap, askUp, askDown, 0) ?? 'WAIT');
    final prefs = await SharedPreferences.getInstance();
    if (pTwap != null) await prefs.setDouble('lock-$start-ptwap', pTwap);
    if (twapSide != null) await prefs.setString('lock-$start-twap-side', twapSide);
    if (cross['side'] != null) await prefs.setString('lock-$start-cross-side', cross['side'].toString());
    try {
      await storeShadow(start, {
        'pTwap': pTwap,
        'twapSide': twapSide,
        'cross': cross,
        'elapsed': elapsed,
      });
    } catch (_) {}
  }

  Future<String> _ideaDecision(double? live, double? beat, double? askUp, double? askDown) async {
    final twapRows = _resolved.where((row) => row['p_twap'] != null).map((row) => {
          'outcome': row['outcome'],
          'p_learned': row['p_twap'],
          'p_market': row['p_market'],
          'shadow_side': row['twap_side'] == 'UP' || row['twap_side'] == 'DOWN' ? row['twap_side'] : 'WAIT',
          'ask_up': row['ask_up'],
          'ask_down': row['ask_down'],
        }).toList();
    final crossRows = _resolved.where((row) => row['p_cross'] != null).map((row) => {
          'outcome': row['outcome'],
          'p_learned': row['p_cross'],
          'p_market': row['p_market'],
          'shadow_side': row['cross_side'] == 'UP' || row['cross_side'] == 'DOWN' ? row['cross_side'] : 'WAIT',
          'ask_up': row['ask_up'],
          'ask_down': row['ask_down'],
        }).toList();
    final opened = <String>[];
    final now = DateTime.now().toUtc().millisecondsSinceEpoch ~/ 1000;
    final start = now - (now % 300);
    final secsLeft = max(0, 300 - (now - start)).toDouble();
    final recent = _twap.where((item) => (item['t'] as int) > (start + 300 - 60)).toList();
    final sum = recent.fold<double>(0, (total, item) => total + (item['p'] as num).toDouble());
    final pTwap = twapFinalProbability(
      price: live,
      strike: beat,
      sigma1m: _sigma(),
      secsLeft: secsLeft,
      observedSum: recent.isEmpty ? null : sum,
      observedN: recent.length,
    );
    final twapSide = pTwap == null ? null : sideIfEdge(pTwap, askUp, askDown, 0);
    if (evaluateGate(twapRows)['gateOpen'] == true && (twapSide == 'UP' || twapSide == 'DOWN')) opened.add(twapSide!);
    double? p5;
    if (askUp != null && askDown != null && askUp + askDown > 0) p5 = askUp / (askUp + askDown);
    final p15 = await _horizon('btc-updown-15m-${_align(900)}');
    final p1h = await _horizon('btc-updown-1h-${_align(3600)}');
    final crossSide = crossHorizon(p5, p15, p1h)['side']?.toString();
    if (evaluateGate(crossRows)['gateOpen'] == true && (crossSide == 'UP' || crossSide == 'DOWN')) opened.add(crossSide!);
    if (opened.length == 1) return opened.first;
    if (opened.length == 2 && opened[0] == opened[1]) return opened.first;
    return 'WAIT';
  }

  double? _sigma() {
    if (_twap.length < 8) return null;
    final values = _twap.map((item) => (item['p'] as num).toDouble()).toList();
    final mean = values.reduce((a, b) => a + b) / values.length;
    final variance = values.map((v) => (v - mean) * (v - mean)).reduce((a, b) => a + b) / (values.length - 1);
    return sqrt(variance);
  }

  String _clock(int? second) {
    final value = second ?? 180;
    final minute = value ~/ 60;
    final rest = (value % 60).toString().padLeft(2, '0');
    return '$minute:$rest';
  }

  int _align(int step) {
    final now = DateTime.now().toUtc().millisecondsSinceEpoch ~/ 1000;
    return now - (now % step);
  }

  Future<double?> _horizon(String slug) async {
    try {
      final payload = await _gamma(slug);
      if (payload == null) return null;
      final markets = payload['markets'];
      if (markets is! List || markets.isEmpty) return null;
      final market = markets.first as Map;
      final prices = jsonDecode(market['outcomePrices'].toString());
      final outcomes = jsonDecode(market['outcomes'].toString());
      if (prices is! List || outcomes is! List) return null;
      for (var i = 0; i < outcomes.length && i < prices.length; i++) {
        if (outcomes[i].toString().toLowerCase() == 'up') return _num(prices[i]);
      }
      return prices.isEmpty ? null : _num(prices.first);
    } catch (_) {
      return null;
    }
  }

  Future<String?> _outcome(int start) async {
    try {
      final payload = await _gamma('btc-updown-5m-$start');
      if (payload == null) return null;
      final markets = payload['markets'];
      if (markets is! List || markets.isEmpty) return null;
      final market = markets.first as Map;
      if (market['closed'] != true && market['umaResolutionStatus']?.toString() != 'resolved') {
        final prices = jsonDecode(market['outcomePrices']?.toString() ?? '[]');
        if (prices is! List || prices.length < 2) return null;
        final up = _num(prices[0]);
        final down = _num(prices[1]);
        if (up == null || down == null || (up < 0.99 && down < 0.99)) return null;
      }
      final prices = jsonDecode(market['outcomePrices'].toString());
      final outcomes = jsonDecode(market['outcomes'].toString());
      if (prices is! List || outcomes is! List) return null;
      var best = 0;
      for (var i = 1; i < prices.length; i++) {
        if ((_num(prices[i]) ?? 0) > (_num(prices[best]) ?? 0)) best = i;
      }
      final side = outcomes[best].toString().toUpperCase();
      return side == 'UP' || side == 'DOWN' ? side : null;
    } catch (_) {
      return null;
    }
  }

  Future<Map<String, dynamic>?> _gamma(String slug) async {
    final res = await http.get(gammaEventsUri(slug)).timeout(const Duration(seconds: 8));
    final payload = jsonDecode(res.body);
    if (payload is! List || payload.isEmpty || payload.first is! Map) return null;
    return Map<String, dynamic>.from(payload.first as Map);
  }

  Future<Map<String, dynamic>> _book(int start) async {
    final payload = await _gamma('btc-updown-5m-$start');
    if (payload == null) return {};
    final markets = payload['markets'];
    if (markets is! List || markets.isEmpty) return {};
    final market = markets.first as Map;
    final tokens = jsonDecode(market['clobTokenIds']?.toString() ?? market['positionIds'].toString());
    final outcomes = jsonDecode(market['outcomes'].toString());
    final out = <String, dynamic>{};
    for (var i = 0; i < outcomes.length && i < tokens.length; i++) {
      final book = await http.get(Uri.parse('https://clob.polymarket.com/book?token_id=${tokens[i]}')).timeout(const Duration(seconds: 8));
      final data = jsonDecode(book.body) as Map;
      out[outcomes[i].toString().toLowerCase()] = {
        'bid': _best(data['bids'], true),
        'ask': _best(data['asks'], false),
        'bidSize': _bestSize(data['bids'], true),
        'askSize': _bestSize(data['asks'], false),
        'bids': _levels(data['bids']),
        'asks': _levels(data['asks']),
      };
    }
    return out;
  }

  List<List<double>> _levels(dynamic levels) {
    if (levels is! List) return [];
    final out = <List<double>>[];
    for (final level in levels) {
      if (level is! Map) continue;
      final price = _num(level['price']);
      final size = _num(level['size'] ?? level['quantity']) ?? 0;
      if (price == null || price <= 0) continue;
      out.add([price, size < 0 ? 0 : size]);
    }
    return out;
  }

  double? _best(dynamic levels, bool bid) {
    final rows = _levels(levels);
    if (rows.isEmpty) return null;
    var best = rows.first[0];
    for (final row in rows) {
      if (bid ? row[0] > best : row[0] < best) best = row[0];
    }
    return best;
  }

  double? _bestSize(dynamic levels, bool bid) {
    final price = _best(levels, bid);
    if (price == null) return null;
    for (final row in _levels(levels)) {
      if (row[0] == price) return row[1];
    }
    return null;
  }

  double? _num(dynamic value) {
    if (value == null) return null;
    return value is num ? value.toDouble() : double.tryParse(value.toString());
  }
}

/// Public context for a device that is not reading the hosted API.
Future<Map<String, dynamic>?> fetchPublicJson(Uri uri) async {
  try {
    final res = await http.get(uri).timeout(const Duration(seconds: 12));
    if (res.statusCode != 200) return null;
    final decoded = jsonDecode(res.body);
    return decoded is Map<String, dynamic> ? decoded : null;
  } catch (_) {
    return null;
  }
}
