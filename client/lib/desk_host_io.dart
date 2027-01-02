import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'live.dart';

LiveDesk? desk;
HttpServer? _server;
final Map<String, dynamic> _cache = {};

void bindDesk(LiveDesk value) {
  desk = value;
}

Future<String> startDeskHost() async {
  if (_server != null) return 'http://127.0.0.1:${_server!.port}/';
  final root = await _extractDesk();
  _server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
  _server!.listen((request) => _handle(request, root));
  return 'http://127.0.0.1:${_server!.port}/';
}

Future<Directory> _extractDesk() async {
  final root = Directory('${Directory.systemTemp.path}/5tc-desk');
  await root.create(recursive: true);
  const files = [
    'index.html',
    'css/5tc.css',
    'js/5tc.js',
    'js/engine.js',
    'js/indicators.js',
  ];
  for (final file in files) {
    final data = await rootBundle.load('assets/desk/$file');
    final out = File('${root.path}/$file');
    await out.parent.create(recursive: true);
    await out.writeAsBytes(data.buffer.asUint8List());
  }
  return root;
}

Future<void> _handle(HttpRequest request, Directory root) async {
  try {
    final path = request.uri.path;
    if (path.startsWith('/api/')) {
      await _api(request);
      return;
    }
    final clean = path == '/' ? '/index.html' : path;
    if (clean.contains('..') || clean.contains('model')) {
      request.response.statusCode = 404;
      await request.response.close();
      return;
    }
    final file = File('${root.path}$clean');
    if (!await file.exists()) {
      request.response.statusCode = 404;
      await request.response.close();
      return;
    }
    final ext = clean.split('.').last;
    request.response.headers.contentType = ContentType.parse(switch (ext) {
      'html' => 'text/html; charset=utf-8',
      'css' => 'text/css; charset=utf-8',
      'js' => 'text/javascript; charset=utf-8',
      _ => 'application/octet-stream',
    });
    await request.response.addStream(file.openRead());
    await request.response.close();
  } catch (_) {
    request.response.statusCode = 500;
    await request.response.close();
  }
}

Future<void> _api(HttpRequest request) async {
  final path = request.uri.path;
  Object body;
  var status = 200;
  try {
    if (path == '/api/health') {
      body = {'ok': true, 'app': '5TC', 'version': '2.5.1', 'auth': 'password', 'time': DateTime.now().toUtc().toIso8601String()};
    } else if (path == '/api/twap') {
      body = await _twap();
    } else if (path == '/api/polymarket') {
      body = await _polymarket(request.uri.queryParameters['slug'] ?? '');
    } else if (path == '/api/paper') {
      body = await _paper();
    } else if (path == '/api/paper.csv') {
      request.response.headers.contentType = ContentType('text', 'csv', charset: 'utf-8');
      request.response.write('window_start,decision,outcome\n');
      for (final row in desk?.resolvedRows() ?? const <Map<String, dynamic>>[]) {
        request.response.write('${row['windowStart'] ?? ''},${row['decision'] ?? ''},${row['outcome'] ?? ''}\n');
      }
      await request.response.close();
      return;
    } else if (path == '/api/futures') {
      body = await _cached('futures', 45, () async {
        final premium = await _json(Uri.parse('https://fapi.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT'));
        final oi = await _json(Uri.parse('https://fapi.binance.com/fapi/v1/openInterest?symbol=BTCUSDT'));
        return {'premium': premium, 'openInterest': oi, 'retrieved_at': DateTime.now().toUtc().toIso8601String()};
      });
    } else if (path == '/api/fng') {
      body = await _cached('fng', 300, () => _json(Uri.parse('https://api.alternative.me/fng/?limit=1&format=json')));
    } else if (path == '/api/news') {
      body = await _news();
    } else if (path == '/api/macro') {
      body = await _macro();
    } else if (path == '/api/geoblock') {
      body = await _json(Uri.parse('https://polymarket.com/api/geoblock'));
    } else if (path == '/api/comments' && request.method == 'POST') {
      body = {'ok': true, 'email_sent': false};
    } else if (path == '/api/visit' && request.method == 'POST') {
      body = {'ok': true};
    } else if (path == '/api/admin/login' || path == '/api/admin/stats') {
      status = 401;
      body = {'error': 'No autorizado'};
    } else {
      status = 404;
      body = {'error': 'sin dato'};
    }
  } catch (_) {
    status = 502;
    body = {'error': 'sin dato'};
  }
  request.response.statusCode = status;
  request.response.headers.contentType = ContentType.json;
  request.response.write(jsonEncode(body));
  await request.response.close();
}

Future<Map<String, dynamic>> _twap() async {
  final now = DateTime.now().toUtc().millisecondsSinceEpoch ~/ 1000;
  final start = now - (now % 300);
  final liveDesk = desk;
  final pair = liveDesk == null ? (await _live(start), await _beat(start)) : await liveDesk.prices(start);
  final live = pair.$1;
  final beat = pair.$2;
  final sigma = await _sigma();
  final shownBeat = beat == null ? null : '\$${beat.toStringAsFixed(2)}';
  final shownLive = live == null ? null : '\$${live.toStringAsFixed(2)}';
  return {
    'official': beat != null,
    'source': beat != null ? 'gamma-priceToBeat' : null,
    'windowStart': start,
    'secondsLeft': max(0, start + 300 - now),
    'strike': beat,
    'strikeReady': beat != null,
    'livePrice': live,
    'twapNow': live,
    'sigma1m': sigma,
    'pUp': null,
    'priceCheck': {
      'priceToBeatShown': shownBeat,
      'priceToBeatPoly': shownBeat,
      'priceToBeatMatch': beat != null,
      'liveShown': shownLive,
      'livePoly': shownLive,
      'liveMatch': live != null,
      'note': 'Price to beat y precio actual salen de Polymarket.',
    },
  };
}

Future<Map<String, dynamic>> _polymarket(String slug) async {
  if (!RegExp(r'^btc-updown-5m-\d{9,11}$').hasMatch(slug)) return {'found': false, 'slug': slug};
  final events = await _list(Uri.parse('https://gamma-api.polymarket.com/events?slug=$slug'));
  if (events.isEmpty || events.first is! Map) return {'found': false, 'slug': slug};
  final event = Map<String, dynamic>.from(events.first as Map);
  final markets = event['markets'];
  if (markets is! List || markets.isEmpty) return {'found': false, 'slug': slug};
  final market = Map<String, dynamic>.from(markets.first as Map);
  final outcomes = _array(market['outcomes']);
  final tokens = _array(market['positionIds'] ?? market['clobTokenIds']);
  final map = <String, String>{};
  for (var i = 0; i < outcomes.length && i < tokens.length; i++) {
    map[outcomes[i].toString().toLowerCase()] = tokens[i].toString();
  }
  final up = await _quote(map['up']);
  final down = await _quote(map['down']);
  final meta = event['eventMetadata'] is Map ? Map<String, dynamic>.from(event['eventMetadata'] as Map) : <String, dynamic>{};
  return {
    'found': true,
    'slug': slug,
    'title': event['title'] ?? market['question'] ?? slug,
    'url': 'https://polymarket.com/event/$slug',
    'upToken': map['up'],
    'downToken': map['down'],
    'up': up,
    'down': down,
    'priceToBeat': _num(meta['priceToBeat']),
    'liquidity': _num(market['liquidity'] ?? event['liquidity']),
    'resolutionSource': market['resolutionSource'] ?? event['resolutionSource'] ?? '',
    'description': market['description'] ?? '',
  };
}

Future<Map<String, dynamic>> _paper() async {
  final live = desk;
  final prefs = await SharedPreferences.getInstance();
  final now = DateTime.now().toUtc().millisecondsSinceEpoch ~/ 1000;
  final start = now - (now % 300);
  final elapsed = now - start;
  final locked = prefs.getBool('lock-$start') ?? false;
  final decision = prefs.getString('lock-$start-side') ?? 'WAIT';
  final rows = live?.resolvedRows() ?? const <Map<String, dynamic>>[];
  final history = rows.reversed.take(12).map((row) => {
        'decision': row['decision'] ?? 'WAIT',
        'outcome': row['outcome'],
        'confidence': null,
        'decisionAt': row['decisionAt'],
        'priceToBeat': row['price_to_beat'],
        'livePrice': row['spot'],
        'finalPrice': null,
        'why': row['why'] ?? 'Post-mortem ${row['verdict'] ?? 'sin dato'}.',
      }).toList();
  return {
    'recorded': rows.length,
    'resolved': rows.length,
    'targetWindows': 3000,
    'directionHits': 0,
    'directionN': 0,
    'brier': null,
    'paperPnlPerShare': null,
    'calibration': [],
    'note': 'Registro local de este aparato. La puerta pública sigue cerrada mientras no haya ventaja demostrada.',
    'model': {
      'windowsLearned': live?.seen ?? 0,
      'targetWindows': 3000,
      'recommendedHitRate': null,
      'recommendedN': 0,
      'coverage': null,
      'pnlAfterFees': null,
      'marketPnlAfterFees': null,
      'gateOpen': false,
      'gateReasons': ['ABSTENERSE hasta muestra suficiente.'],
      'calibration': [],
      'updatedAt': null,
    },
    'board': {
      'windowStart': start,
      'locked': locked,
      'decision': locked ? decision : 'WAIT',
      'decisionAt': locked ? DateTime.now().toUtc().toIso8601String() : null,
      'confidence': prefs.getDouble('lock-$start-conf'),
      'priceToBeat': null,
      'livePrice': null,
      'askUp': prefs.getDouble('lock-$start-ask-up'),
      'askDown': prefs.getDouble('lock-$start-ask-down'),
      'commitSecond': 180,
      'elapsed': elapsed,
      'history': history,
      'lessons': [],
      'timing': {'commitSecond': 180, 'reason': 'No se decide antes de 180 s.'},
    },
  };
}

Future<Map<String, dynamic>> _news() async {
  try {
    final uri = Uri.parse('https://api.gdeltproject.org/api/v2/doc/doc?query=bitcoin&mode=ArtList&maxrecords=10&format=json&timespan=1d');
    final payload = await _json(uri).timeout(const Duration(seconds: 8));
    final articles = payload is Map && payload['articles'] is List ? payload['articles'] as List : const [];
    return {'articles': articles, 'provider': 'GDELT DOC 2.0', 'note': articles.isEmpty ? 'Sin titulares ahora. No se inventan noticias.' : null};
  } catch (_) {
    return {'articles': [], 'provider': 'GDELT DOC 2.0', 'note': 'GDELT no respondió. No se inventan titulares.'};
  }
}

Future<Map<String, dynamic>> _macro() async {
  try {
    final today = DateTime.now().toUtc();
    final from = today.subtract(const Duration(days: 1)).toIso8601String().substring(0, 10);
    final to = today.add(const Duration(days: 8)).toIso8601String().substring(0, 10);
    final uri = Uri.parse('https://xoomar.com/api/markets/calendar?importance=high,med&from=$from&to=$to');
    final payload = await _json(uri);
    final raw = payload is Map && payload['events'] is List ? payload['events'] as List : (payload is List ? payload : const []);
    final events = <Map<String, dynamic>>[];
    for (final item in raw) {
      if (item is! Map) continue;
      events.add({
        'name': item['name'] ?? item['title'] ?? 'Evento',
        'scheduledAt': item['scheduledAt'] ?? item['date'],
        'importance': item['importance'] ?? '',
        'previous': item['previous'],
        'actual': item['actual'],
      });
    }
    return {'events': events, 'source': 'XOOMAR', 'empty': events.isEmpty, 'note': events.isEmpty ? 'Sin eventos. No se inventa un calendario.' : 'Horarios de la fuente.'};
  } catch (_) {
    return {'events': [], 'source': null, 'empty': true, 'note': 'Calendario macro no disponible. No se inventan eventos.'};
  }
}

Future<dynamic> _cached(String key, int ttl, Future<dynamic> Function() load) async {
  final hit = _cache[key];
  if (hit is Map && DateTime.now().millisecondsSinceEpoch - (hit['at'] as int) < ttl * 1000) return hit['value'];
  final value = await load();
  _cache[key] = {'at': DateTime.now().millisecondsSinceEpoch, 'value': value};
  return value;
}

Future<double?> _beat(int start) async {
  final events = await _list(Uri.parse('https://gamma-api.polymarket.com/events?slug=btc-updown-5m-$start'));
  if (events.isEmpty || events.first is! Map) return null;
  final meta = (events.first as Map)['eventMetadata'];
  if (meta is Map) return _num(meta['priceToBeat']);
  return null;
}

Future<double?> _live(int start) async {
  final uri = Uri.https('polymarket.com', '/api/crypto/price-history', {
    'symbol': 'BTC',
    'eventStartTime': DateTime.fromMillisecondsSinceEpoch(start * 1000, isUtc: true).toIso8601String(),
    'twapEnabled': 'true',
    'twapLookbackSeconds': '60',
    'variant': 'fiveminute',
  });
  final payload = await _list(uri);
  if (payload.isEmpty || payload.last is! Map) return null;
  return _num((payload.last as Map)['value']);
}

Future<double?> _sigma() async {
  final rows = await _list(Uri.parse('https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1m&limit=60'));
  final closes = <double>[];
  for (final row in rows) {
    if (row is List && row.length > 4) {
      final close = _num(row[4]);
      if (close != null) closes.add(close);
    }
  }
  if (closes.length < 3) return null;
  final diffs = <double>[];
  for (var i = 1; i < closes.length; i++) {
    diffs.add(closes[i] - closes[i - 1]);
  }
  final mean = diffs.reduce((a, b) => a + b) / diffs.length;
  final variance = diffs.map((d) => (d - mean) * (d - mean)).reduce((a, b) => a + b) / (diffs.length - 1);
  return sqrt(variance);
}

Future<Map<String, dynamic>> _quote(String? token) async {
  if (token == null) return {'bid': null, 'ask': null};
  final book = await _json(Uri.parse('https://clob.polymarket.com/book?token_id=$token'));
  if (book is! Map) return {'bid': null, 'ask': null};
  return {
    'bid': _best(book['bids'], true),
    'ask': _best(book['asks'], false),
    'bidSize': null,
    'askSize': null,
  };
}

double? _best(dynamic levels, bool bid) {
  if (levels is! List || levels.isEmpty) return null;
  double? best;
  for (final level in levels) {
    if (level is! Map) continue;
    final price = _num(level['price']);
    if (price == null) continue;
    if (best == null || (bid ? price > best : price < best)) best = price;
  }
  return best;
}

Future<dynamic> _json(Uri uri) async {
  final res = await http.get(uri).timeout(const Duration(seconds: 10));
  if (res.statusCode != 200) throw StateError('http');
  return jsonDecode(res.body);
}

Future<List<dynamic>> _list(Uri uri) async {
  final payload = await _json(uri);
  return payload is List ? payload : const [];
}

List<dynamic> _array(dynamic value) {
  if (value is List) return value;
  if (value is String) {
    final parsed = jsonDecode(value);
    return parsed is List ? parsed : const [];
  }
  return const [];
}

double? _num(dynamic value) {
  if (value == null) return null;
  return value is num ? value.toDouble() : double.tryParse(value.toString());
}
