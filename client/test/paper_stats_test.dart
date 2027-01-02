import 'package:five_tc/paper_stats.dart';
import 'package:five_tc/poly_prices.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

void main() {
  test('paper hit rate counts resolved public decisions', () {
    final scored = paperHitCounts([
      {'decision': 'UP', 'outcome': 'UP'},
      {'decision': 'DOWN', 'outcome': 'UP'},
      {'decision': 'WAIT', 'outcome': 'DOWN'},
      {'decision': 'DOWN', 'outcome': null},
    ]);
    expect(scored.$1, 1);
    expect(scored.$2, 2);
  });

  test('missing paper prices stay empty', () {
    expect(paperPrice(null), isNull);
    expect(paperPrice(0), isNull);
    expect(paperPrice(47108.39), 47108.39);
  });

  test('closed window reads price to beat and final price', () async {
    final client = MockClient((request) async {
      return http.Response(
        '[{"eventMetadata":{"priceToBeat":47091.33,"finalPrice":47108.39}}]',
        200,
        headers: {'content-type': 'application/json'},
      );
    });
    final closed = await PolyPrices(client: client).closedPrices(300);
    expect(closed.$1, 47091.33);
    expect(closed.$2, 47108.39);
  });
}
