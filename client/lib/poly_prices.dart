import 'dart:convert';

import 'package:http/http.dart' as http;

/// Precio BTC usable. Cero, negativo o vacío no es un precio.
double? positivePrice(dynamic value) {
  if (value == null) return null;
  final parsed = value is num ? value.toDouble() : double.tryParse(value.toString());
  if (parsed == null || !parsed.isFinite || parsed <= 0) return null;
  return parsed;
}

String isoZ(int stamp) {
  final utc = DateTime.fromMillisecondsSinceEpoch(stamp * 1000, isUtc: true);
  String two(int n) => n.toString().padLeft(2, '0');
  return '${utc.year}-${two(utc.month)}-${two(utc.day)}T${two(utc.hour)}:${two(utc.minute)}:${two(utc.second)}Z';
}

/// Gamma cachea cada URL hasta 5 minutos. El parámetro variable evita una barrera vieja.
Uri gammaEventsUri(String slug, {int? nonce}) {
  return Uri.https('gamma-api.polymarket.com', '/events', {
    'slug': slug,
    '_': '${nonce ?? DateTime.now().millisecondsSinceEpoch}',
  });
}

/// La misma consulta que Polymarket deja sin caché. Sin historySeed la respuesta
/// pública puede quedar vacía al abrir la ventana.
Uri twapHistoryUri(int start) {
  return Uri.https('polymarket.com', '/api/crypto/price-history', {
    'symbol': 'BTC',
    'eventStartTime': isoZ(start),
    'twapEnabled': 'true',
    'historySeed': 'true',
    'twapLookbackSeconds': '60',
    'variant': 'fiveminute',
    'endDate': isoZ(start + 300),
  });
}

Uri openPriceUri(int start) {
  return Uri.https('polymarket.com', '/api/crypto/crypto-price', {
    'symbol': 'BTC',
    'eventStartTime': isoZ(start),
    'variant': 'fiveminute',
    'endDate': isoZ(start + 300),
    'twapEnabled': 'true',
    'twapLookbackSeconds': '60',
  });
}

class PolyQuote {
  const PolyQuote({
    required this.windowStart,
    this.livePrice,
    this.liveAt,
    this.liveStale = false,
    this.priceToBeat,
    this.beatSource,
    this.official = false,
    this.openPrice,
  });

  final int windowStart;
  final double? livePrice;
  final int? liveAt;
  final bool liveStale;
  final double? priceToBeat;
  final String? beatSource;
  final bool official;
  final double? openPrice;
}

/// Lectura directa de Polymarket para el APK y el EXE. Conserva el último precio bueno.
class PolyPrices {
  PolyPrices({http.Client? client}) : _client = client ?? http.Client();

  final http.Client _client;
  PolyQuote? _last;

  PolyQuote? get last => _last;

  Future<PolyQuote> read(int start) async {
    final live = await _live(start);
    final beat = await _beat(start);
    final previous = _last;
    final sameWindow = previous != null && previous.windowStart == start;
    var livePrice = live.$1;
    var liveAt = live.$2;
    var liveStale = live.$3;
    if (livePrice == null && sameWindow && previous.livePrice != null) {
      livePrice = previous.livePrice;
      liveAt = previous.liveAt;
      liveStale = true;
    }
    var priceToBeat = beat.$1;
    var source = beat.$2;
    var official = beat.$3;
    if (priceToBeat == null && sameWindow && previous.priceToBeat != null) {
      priceToBeat = previous.priceToBeat;
      source = previous.beatSource;
      official = previous.official;
    }
    final quote = PolyQuote(
      windowStart: start,
      livePrice: livePrice,
      liveAt: liveAt,
      liveStale: liveStale,
      priceToBeat: priceToBeat,
      beatSource: source,
      official: official && priceToBeat != null,
      openPrice: beat.$4,
    );
    if (quote.livePrice != null || quote.priceToBeat != null) _last = quote;
    return quote;
  }

  Future<(double?, double?)> closedPrices(int start) async {
    try {
      final event = await gammaEvent('btc-updown-5m-$start');
      final meta = event?['eventMetadata'];
      if (meta is! Map) return (null, null);
      return (positivePrice(meta['priceToBeat']), positivePrice(meta['finalPrice']));
    } catch (_) {
      return (null, null);
    }
  }

  Future<Map<String, dynamic>?> gammaEvent(String slug) async {
    final payload = await _get(gammaEventsUri(slug));
    if (payload is! List || payload.isEmpty || payload.first is! Map) return null;
    return Map<String, dynamic>.from(payload.first as Map);
  }

  Future<(double?, int?, bool)> _live(int start) async {
    final current = await _historyLast(start);
    if (current.$1 != null) return (current.$1, current.$2, false);
    final previous = await _historyLast(start - 300);
    if (previous.$1 != null) return (previous.$1, previous.$2, true);
    return (null, null, false);
  }

  Future<(double?, int?)> _historyLast(int start) async {
    try {
      final payload = await _get(twapHistoryUri(start));
      if (payload is! List || payload.isEmpty || payload.last is! Map) return (null, null);
      final last = payload.last as Map;
      final price = positivePrice(last['value']);
      final stamp = last['timestamp'];
      final at = stamp is num ? stamp.toInt() : int.tryParse('$stamp');
      return (price, at);
    } catch (_) {
      return (null, null);
    }
  }

  Future<(double?, String?, bool, double?)> _beat(int start) async {
    double? openPrice;
    try {
      final opened = await _get(openPriceUri(start));
      if (opened is Map) openPrice = positivePrice(opened['openPrice']);
    } catch (_) {}
    try {
      final current = await gammaEvent('btc-updown-5m-$start');
      final meta = current?['eventMetadata'];
      final beat = meta is Map ? positivePrice(meta['priceToBeat']) : null;
      if (beat != null) return (beat, 'gamma-priceToBeat', true, openPrice);
    } catch (_) {}
    try {
      final previous = await gammaEvent('btc-updown-5m-${start - 300}');
      final meta = previous?['eventMetadata'];
      final finalPrice = meta is Map ? positivePrice(meta['finalPrice']) : null;
      if (finalPrice != null) return (finalPrice, 'gamma-previous-finalPrice', true, openPrice);
    } catch (_) {}
    if (openPrice != null) return (openPrice, 'polymarket-openPrice', false, openPrice);
    return (null, null, false, null);
  }

  Future<dynamic> _get(Uri uri) async {
    final res = await _client.get(uri, headers: const {'Accept': 'application/json'}).timeout(const Duration(seconds: 8));
    if (res.statusCode != 200) throw StateError('http ${res.statusCode}');
    return jsonDecode(res.body);
  }
}
