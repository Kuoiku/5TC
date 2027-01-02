import 'dart:convert';

import 'package:five_tc/poly_prices.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

void main() {
  test('zero and empty values are not prices', () {
    expect(positivePrice(0), isNull);
    expect(positivePrice('0'), isNull);
    expect(positivePrice(null), isNull);
    expect(positivePrice(-1), isNull);
    expect(positivePrice(47153.76), 47153.76);
  });

  test('gamma and twap urls avoid the cached empty responses', () {
    final gamma = gammaEventsUri('btc-updown-5m-100', nonce: 7);
    expect(gamma.queryParameters['slug'], 'btc-updown-5m-100');
    expect(gamma.queryParameters['_'], '7');
    final history = twapHistoryUri(1_700_000_000);
    expect(history.queryParameters['historySeed'], 'true');
    expect(history.queryParameters['endDate'], isoZ(1_700_000_300));
    expect(history.queryParameters['twapLookbackSeconds'], '60');
  });

  test('reads live twap and official beat, and ignores a zero', () async {
    final client = MockClient((request) async {
      final url = request.url.toString();
      if (url.contains('price-history') && request.url.queryParameters['eventStartTime'] == isoZ(300)) {
        return http.Response(jsonEncode([
          {'timestamp': 300000, 'value': 0},
          {'timestamp': 302000, 'value': 64010.5},
        ]), 200);
      }
      if (url.contains('crypto-price')) {
        return http.Response(jsonEncode({'openPrice': 64000.25}), 200);
      }
      if (request.url.queryParameters['slug'] == 'btc-updown-5m-300') {
        expect(request.url.queryParameters['_'], isNotEmpty);
        return http.Response(jsonEncode([
          {'eventMetadata': {'priceToBeat': 64000.25}},
        ]), 200);
      }
      return http.Response('[]', 200);
    });
    final quote = await PolyPrices(client: client).read(300);
    expect(quote.livePrice, 64010.5);
    expect(quote.liveStale, isFalse);
    expect(quote.priceToBeat, 64000.25);
    expect(quote.official, isTrue);
    expect(quote.beatSource, 'gamma-priceToBeat');
  });

  test('falls back to the previous final price and keeps the last good live price', () async {
    var liveCalls = 0;
    final client = MockClient((request) async {
      final url = request.url.toString();
      if (url.contains('price-history') && request.url.queryParameters['eventStartTime'] == isoZ(600)) {
        liveCalls += 1;
        if (liveCalls == 1) {
          return http.Response(jsonEncode([
            {'timestamp': 600000, 'value': 65000.1},
          ]), 200);
        }
        return http.Response('[]', 200);
      }
      if (url.contains('crypto-price')) {
        return http.Response(jsonEncode({'openPrice': 64990}), 200);
      }
      if (request.url.queryParameters['slug'] == 'btc-updown-5m-600') {
        return http.Response(jsonEncode([
          {'eventMetadata': null},
        ]), 200);
      }
      if (request.url.queryParameters['slug'] == 'btc-updown-5m-300') {
        return http.Response(jsonEncode([
          {'eventMetadata': {'finalPrice': 64990.4}},
        ]), 200);
      }
      return http.Response('[]', 200);
    });
    final prices = PolyPrices(client: client);
    final first = await prices.read(600);
    expect(first.livePrice, 65000.1);
    expect(first.priceToBeat, 64990.4);
    expect(first.beatSource, 'gamma-previous-finalPrice');
    final second = await prices.read(600);
    expect(second.livePrice, 65000.1);
    expect(second.liveStale, isTrue);
    expect(second.priceToBeat, 64990.4);
  });
}
