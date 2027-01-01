import 'package:flutter_test/flutter_test.dart';
import 'package:five_tc/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('policy gate blocks the desk', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await tester.pumpWidget(const FiveTcApp());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.text('Política y privacidad'), findsOneWidget);
    expect(find.text('Acepto y entro'), findsOneWidget);
  });
}
