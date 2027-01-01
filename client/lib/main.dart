import 'dart:async';
import 'dart:convert';

import 'package:five_tc_brain/decide.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'live.dart';

const bg = Color(0xFF050914);
const panel = Color(0xFF0A1422);
const line = Color(0xFF1C2C3E);
const text = Color(0xFFEEF4F8);
const muted = Color(0xFF93A6B8);
const cyan = Color(0xFF3CE7FF);
const green = Color(0xFF39FF9A);
const red = Color(0xFFFF4D6D);

void main() {
  runApp(const FiveTcApp());
}

class FiveTcApp extends StatelessWidget {
  const FiveTcApp({super.key});

  @override
  Widget build(BuildContext context) {
    final base = ThemeData.dark(useMaterial3: true);
    return MaterialApp(
      title: '5TC',
      debugShowCheckedModeBanner: false,
      theme: base.copyWith(scaffoldBackgroundColor: bg),
      home: const Gate(),
    );
  }
}

class Gate extends StatefulWidget {
  const Gate({super.key});
  @override
  State<Gate> createState() => _GateState();
}

class _GateState extends State<Gate> {
  bool? accepted;

  @override
  void initState() {
    super.initState();
    SharedPreferences.getInstance().then((prefs) {
      setState(() => accepted = prefs.getBool('policyAccepted') ?? false);
    });
  }

  @override
  Widget build(BuildContext context) {
    if (accepted == null) {
      return const Scaffold(body: Center(child: CircularProgressIndicator(color: cyan)));
    }
    if (accepted == false) {
      return PolicyPage(onAccept: () async {
        final prefs = await SharedPreferences.getInstance();
        await prefs.setBool('policyAccepted', true);
        setState(() => accepted = true);
      });
    }
    return const DeskPage();
  }
}

class PolicyPage extends StatelessWidget {
  const PolicyPage({super.key, required this.onAccept});
  final VoidCallback onAccept;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 640),
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(28),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('Política y privacidad', style: GoogleFonts.inter(fontSize: 28, fontWeight: FontWeight.w600)),
                const SizedBox(height: 16),
                const Text(
                  '5TC es una mesa de lectura. No envía órdenes, no pide wallet y no mueve dinero.\n\n'
                  'La decisión UP, DOWN o WAIT es una lectura del mercado BTC de cinco minutos. No es una recomendación de inversión ni una probabilidad garantizada.\n\n'
                  'El precio de resolución es el TWAP Chainlink de 60 segundos. Esta versión usa el historial público que publica Polymarket, porque el stream directo de Chainlink pide credenciales de pago.\n\n'
                  'Los comentarios se guardan en el servidor cuando usas la web publicada. En el teléfono y en Windows, la aceptación de esta política queda solo en este aparato.\n\n'
                  'Polymarket puede restringir el uso según la región. Tú decides si abres esa plataforma.',
                  style: TextStyle(color: muted, height: 1.45),
                ),
                const SizedBox(height: 24),
                FilledButton(
                  onPressed: onAccept,
                  style: FilledButton.styleFrom(backgroundColor: cyan, foregroundColor: bg),
                  child: const Text('Acepto y entro'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class DeskPage extends StatefulWidget {
  const DeskPage({super.key});
  @override
  State<DeskPage> createState() => _DeskPageState();
}

class _DeskPageState extends State<DeskPage> {
  Map<String, dynamic>? desk;
  Map<String, dynamic>? news;
  Map<String, dynamic>? macro;
  Map<String, dynamic>? futures;
  Map<String, dynamic>? fear;
  String? error;
  Timer? timer;
  int section = 0;
  DateTime? lastContext;
  final live = LiveDesk();

  @override
  void initState() {
    super.initState();
    _boot();
    timer = Timer.periodic(const Duration(seconds: 1), (_) => refresh(light: true));
  }

  Future<void> _boot() async {
    try {
      final jsonText = await rootBundle.loadString('assets/pretrained.json');
      final sidecar = await rootBundle.loadString('assets/pretrained.sha256');
      await live.loadModel(jsonText, sidecar);
    } catch (_) {}
    await refresh();
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  Future<void> refresh({bool light = false}) async {
    try {
      await live.refresh();
      setState(() {
        desk = live.desk;
        error = live.error;
      });
      final articles = news?['articles'];
      final newsEmpty = articles is! List || articles.isEmpty;
      final due = lastContext == null || DateTime.now().difference(lastContext!) > const Duration(seconds: 20);
      if (!light || (newsEmpty && due)) {
        lastContext = DateTime.now();
        news = await _context('/api/news');
        macro = await _context('/api/macro');
        futures = await _context('/api/futures');
        fear = await _context('/api/fng');
        if (mounted) setState(() {});
      }
    } catch (err) {
      if (mounted) setState(() => error = 'Sin datos ahora. La lectura queda en WAIT.');
    }
  }

  Future<Map<String, dynamic>?> _context(String path) async {
    if (kIsWeb) return _get(path);
    final hosted = await _get(path);
    if (hosted != null) return hosted;
    return _standaloneContext(path);
  }

  Future<Map<String, dynamic>?> _standaloneContext(String path) async {
    if (path == '/api/fng') {
      return fetchPublicJson(Uri.parse('https://api.alternative.me/fng/?limit=1&format=json'));
    }
    if (path == '/api/futures') {
      final premium = await fetchPublicJson(Uri.parse('https://fapi.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT'));
      final oi = await fetchPublicJson(Uri.parse('https://fapi.binance.com/fapi/v1/openInterest?symbol=BTCUSDT'));
      if (premium == null && oi == null) return null;
      return {'premium': premium, 'openInterest': oi};
    }
    if (path == '/api/news') {
      final uri = Uri.https('api.gdeltproject.org', '/api/v2/doc/doc', {
        'query': 'bitcoin',
        'mode': 'ArtList',
        'format': 'json',
        'maxrecords': '8',
        'sort': 'datedesc',
      });
      final payload = await fetchPublicJson(uri);
      if (payload == null) {
        return {'articles': [], 'note': 'GDELT no respondió. No se inventan titulares.'};
      }
      return payload;
    }
    if (path == '/api/macro') {
      final today = DateTime.now().toUtc();
      final start = today.subtract(const Duration(days: 1)).toIso8601String().substring(0, 10);
      final end = today.add(const Duration(days: 8)).toIso8601String().substring(0, 10);
      final uri = Uri.https('xoomar.com', '/api/markets/calendar', {
        'importance': 'high,med',
        'from': start,
        'to': end,
      });
      final payload = await fetchPublicJson(uri);
      final rows = payload?['data'];
      if (rows is! List) return {'events': [], 'note': 'Calendario sin datos todavía.'};
      return {
        'events': rows.whereType<Map>().map((item) => {
              'name': item['eventName'],
              'scheduledAt': item['scheduledAt'],
            }).toList(),
      };
    }
    return null;
  }

  Future<Map<String, dynamic>?> _get(String path) async {
    try {
      final res = await http.get(Uri.parse(path)).timeout(const Duration(seconds: 12));
      if (res.statusCode != 200) return null;
      final decoded = jsonDecode(res.body);
      return decoded is Map<String, dynamic> ? decoded : null;
    } catch (_) {
      return null;
    }
  }

  @override
  Widget build(BuildContext context) {
    final now = DateTime.now().toUtc().millisecondsSinceEpoch ~/ 1000;
    final start = now - (now % 300);
    final elapsed = now - start;
    final left = 300 - elapsed;
    final locked = desk?['locked'] == true;
    final reading = readingNow(elapsed: elapsed, locked: locked, decision: desk?['decision']?.toString());
    final confidence = reading == 'WAIT' ? null : (desk?['confidence'] as num?)?.toDouble();
    final wide = MediaQuery.sizeOf(context).width >= 980;
    final showLearnOnly = !wide && section == 1;

    return Scaffold(
      body: Stack(
        children: [
          Positioned(
            top: 72,
            right: 28,
            child: IgnorePointer(
              child: Opacity(
                opacity: 0.16,
                child: SizedBox(
                  width: 64,
                  height: 40,
                  child: CustomPaint(painter: _GridPainter()),
                ),
              ),
            ),
          ),
          Column(
            children: [
              _TopBar(windows: desk?['windows']),
              Expanded(
                child: ListView(
                  padding: const EdgeInsets.fromLTRB(20, 8, 20, 32),
                  children: [
                    if (!showLearnOnly) ...[
                    _Prices(desk: desk, left: left),
                    const SizedBox(height: 16),
                    if (wide)
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(child: _Decision(reading: reading, confidence: confidence)),
                          const SizedBox(width: 16),
                          Expanded(child: _Book(desk: desk)),
                        ],
                      )
                    else ...[
                      _Decision(reading: reading, confidence: confidence),
                      const SizedBox(height: 16),
                      _Book(desk: desk),
                    ],
                    const SizedBox(height: 16),
                    _Context(futures: futures, fear: fear),
                    const SizedBox(height: 16),
                    _News(news: news, macro: macro),
                    const SizedBox(height: 16),
                    ],
                    const LearnSection(),
                    if (error != null) Padding(padding: const EdgeInsets.only(top: 12), child: Text(error!, style: const TextStyle(color: muted))),
                    const SizedBox(height: 16),
                    const CommentBox(),
                    const SizedBox(height: 12),
                    TextButton(
                      onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => PolicyPage(onAccept: () => Navigator.pop(context)))),
                      child: const Text('Política y privacidad', style: TextStyle(color: muted)),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ],
      ),
      bottomNavigationBar: wide
          ? null
          : NavigationBar(
              selectedIndex: section,
              backgroundColor: panel,
              onDestinationSelected: (index) => setState(() => section = index),
              destinations: const [
                NavigationDestination(icon: Icon(Icons.show_chart), label: 'Mesa'),
                NavigationDestination(icon: Icon(Icons.menu_book), label: 'Learn'),
              ],
            ),
    );
  }
}

class _TopBar extends StatelessWidget {
  const _TopBar({required this.windows});
  final dynamic windows;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.fromLTRB(20, 16, 20, 12),
      decoration: const BoxDecoration(border: Border(bottom: BorderSide(color: line))),
      child: Row(
        children: [
          Text('5TC', style: GoogleFonts.inter(fontWeight: FontWeight.w700, fontSize: 20)),
          const SizedBox(width: 10),
          const Text('BTC 5 minutos', style: TextStyle(color: muted)),
          const Spacer(),
          Container(width: 8, height: 8, decoration: const BoxDecoration(color: cyan, shape: BoxShape.circle)),
          const SizedBox(width: 8),
          const Text('EN VIVO', style: TextStyle(color: cyan, fontSize: 12, letterSpacing: 0.6)),
          const SizedBox(width: 12),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            decoration: BoxDecoration(border: Border.all(color: line), borderRadius: BorderRadius.circular(99)),
            child: Text('${windows ?? '—'}', style: GoogleFonts.ibmPlexMono(fontSize: 12, color: muted)),
          ),
        ],
      ),
    );
  }
}

class _Prices extends StatelessWidget {
  const _Prices({required this.desk, required this.left});
  final Map<String, dynamic>? desk;
  final int left;

  @override
  Widget build(BuildContext context) {
    final match = desk?['priceMatch'] == true;
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: panel,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: line),
      ),
      child: Column(
        children: [
          Row(
            children: [
              Expanded(child: _PriceBox(label: 'Precio en vivo', value: desk?['livePrice'])),
              const SizedBox(width: 12),
              Expanded(child: _PriceBox(label: 'Price to beat', value: desk?['priceToBeat'])),
              const SizedBox(width: 12),
              Column(
                children: [
                  Text(_clock(left), style: GoogleFonts.ibmPlexMono(fontSize: 28, fontWeight: FontWeight.w600, color: cyan)),
                  const Text('cierre', style: TextStyle(color: muted, fontSize: 12)),
                ],
              ),
              const SizedBox(width: 12),
              Container(
                width: 10,
                height: 10,
                decoration: BoxDecoration(color: match ? green : red, shape: BoxShape.circle),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: Text(desk?['priceSource']?.toString() ?? 'Esperando el TWAP público', style: const TextStyle(color: muted, fontSize: 12)),
          ),
        ],
      ),
    );
  }
}

class _PriceBox extends StatelessWidget {
  const _PriceBox({required this.label, required this.value});
  final String label;
  final dynamic value;

  @override
  Widget build(BuildContext context) {
    final number = value is num ? value.toDouble() : null;
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(color: const Color(0xFF08111C), borderRadius: BorderRadius.circular(8), border: Border.all(color: line)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: const TextStyle(color: muted, fontSize: 12)),
          const SizedBox(height: 4),
          FittedBox(
            fit: BoxFit.scaleDown,
            alignment: Alignment.centerLeft,
            child: Text(
              pagePrice(number) ?? '—',
              maxLines: 1,
              softWrap: false,
              style: GoogleFonts.ibmPlexMono(fontSize: 26, fontWeight: FontWeight.w600, color: Colors.white),
            ),
          ),
        ],
      ),
    );
  }
}

class _Decision extends StatelessWidget {
  const _Decision({required this.reading, required this.confidence});
  final String reading;
  final double? confidence;

  @override
  Widget build(BuildContext context) {
    final color = reading == 'UP' ? green : reading == 'DOWN' ? red : text;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(color: panel, borderRadius: BorderRadius.circular(8), border: Border.all(color: line)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('Decisión', style: TextStyle(color: cyan, fontWeight: FontWeight.w600)),
          const SizedBox(height: 8),
          Text(reading, style: GoogleFonts.inter(fontSize: 42, fontWeight: FontWeight.w700, color: color)),
          if (confidence != null)
            Text('Confianza ${(confidence! * 100).toStringAsFixed(1)}%', style: GoogleFonts.ibmPlexMono(color: muted)),
        ],
      ),
    );
  }
}

class _Book extends StatelessWidget {
  const _Book({required this.desk});
  final Map<String, dynamic>? desk;

  @override
  Widget build(BuildContext context) {
    final up = desk?['up'] as Map?;
    final down = desk?['down'] as Map?;
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(color: panel, borderRadius: BorderRadius.circular(8), border: Border.all(color: line)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('Libro Polymarket', style: TextStyle(color: muted)),
          const SizedBox(height: 10),
          _quote('UP', up, green),
          const SizedBox(height: 8),
          _quote('DOWN', down, red),
        ],
      ),
    );
  }

  Widget _quote(String label, Map? side, Color color) {
    final ask = side?['ask'];
    final bid = side?['bid'];
    return Row(
      children: [
        SizedBox(width: 64, child: Text(label, style: TextStyle(color: color, fontWeight: FontWeight.w600))),
        Flexible(child: Text('ask ${_cents(ask)}  bid ${_cents(bid)}', style: GoogleFonts.ibmPlexMono(), overflow: TextOverflow.ellipsis)),
      ],
    );
  }
}

class _Context extends StatelessWidget {
  const _Context({required this.futures, required this.fear});
  final Map<String, dynamic>? futures;
  final Map<String, dynamic>? fear;

  @override
  Widget build(BuildContext context) {
    final premium = futures?['premium'] as Map?;
    final oi = futures?['openInterest'] as Map?;
    final fng = (fear?['data'] is List && (fear!['data'] as List).isNotEmpty) ? (fear!['data'] as List).first as Map : null;
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(color: panel, borderRadius: BorderRadius.circular(8), border: Border.all(color: line)),
      child: Wrap(
        spacing: 24,
        runSpacing: 12,
        children: [
          _metric('Fear & Greed', fng == null ? '—' : '${fng['value']} · ${fng['value_classification']}'),
          _metric('Funding', premium == null ? '—' : '${premium['lastFundingRate'] ?? '—'}'),
          _metric('Open interest', oi == null ? '—' : '${oi['openInterest'] ?? '—'}'),
          _metric('Mark / index', premium == null ? '—' : '${_money(premium['markPrice'])} / ${_money(premium['indexPrice'])}'),
        ],
      ),
    );
  }

  Widget _metric(String label, String value) {
    return SizedBox(
      width: 180,
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(label, style: const TextStyle(color: muted, fontSize: 12)),
        Text(value, style: GoogleFonts.ibmPlexMono(fontSize: 14)),
      ]),
    );
  }
}

class _News extends StatelessWidget {
  const _News({required this.news, required this.macro});
  final Map<String, dynamic>? news;
  final Map<String, dynamic>? macro;

  @override
  Widget build(BuildContext context) {
    final articles = (news?['articles'] as List?) ?? const [];
    final events = (macro?['events'] as List?) ?? const [];
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(color: panel, borderRadius: BorderRadius.circular(8), border: Border.all(color: line)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('Calendario', style: TextStyle(color: muted)),
          const SizedBox(height: 8),
          if (events.isEmpty) Text(macro?['note']?.toString() ?? 'Calendario sin datos todavía.', style: const TextStyle(color: muted)),
          ...events.take(4).map((item) => Text('${_when(item['scheduledAt'])}  ${item['name']}', style: const TextStyle(fontSize: 13))),
          const SizedBox(height: 12),
          const Text('Noticias GDELT', style: TextStyle(color: muted)),
          const SizedBox(height: 8),
          if (articles.isEmpty) Text(news?['note']?.toString() ?? 'Noticias sin datos todavía.', style: const TextStyle(color: muted)),
          ...articles.take(5).map((item) => Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Text(item['title']?.toString() ?? '', style: const TextStyle(fontSize: 13)),
              )),
        ],
      ),
    );
  }
}

class LearnSection extends StatelessWidget {
  const LearnSection({super.key});

  @override
  Widget build(BuildContext context) {
    const items = [
      ['Precio en vivo', 'Es el último TWAP Chainlink de 60 segundos que Polymarket publica. No es el precio de Binance.'],
      ['Price to beat', 'Es la barrera de esta ventana. Si el TWAP final queda igual o arriba, el resultado es UP. Si queda abajo, es DOWN.'],
      ['Punto verde o rojo', 'Verde: el price to beat y el precio en vivo coinciden con Polymarket. Rojo: todavía no coinciden o falta un dato.'],
      ['Cuenta atrás', 'Segundos que faltan para el cierre de la ventana de cinco minutos.'],
      ['Decisión', 'WAIT antes de los 3:00. Desde los 3:00 puede quedar UP, DOWN o WAIT. Al cerrar la ventana vuelve a WAIT.'],
      ['Confianza', 'Solo aparece junto a UP o DOWN. En WAIT no se muestra.'],
      ['Libro', 'Ask es el precio para comprar ese lado. Bid es el precio para venderlo. Son precios de Polymarket, entre 0 y 1.'],
      ['Fundamental', 'Fear & Greed es el ánimo diario del mercado cripto. El calendario lista eventos macro de EE. UU. Ninguno de los dos decide solo la ventana de cinco minutos.'],
      ['Fear & Greed', 'Un número de 0 a 100. Bajo: miedo. Alto: codicia. Es contexto, no la decisión.'],
      ['Derivados', 'Funding, open interest y mark/index salen de futuros de Binance. Sirven para ver el contexto del mercado de futuros.'],
      ['Funding', 'Pago periódico entre largos y cortos. Positivo: los largos pagan. No decide solo.'],
      ['Open interest', 'Contratos de futuros abiertos. Mide tamaño, no dirección.'],
      ['Mark / index', 'Precio de marca y precio índice de futuros. No es el TWAP de resolución.'],
      ['Calendario', 'Eventos macro de EE. UU. Si la fuente falla, la lista queda vacía y no se inventa nada.'],
      ['Noticias GDELT', 'Titulares públicos sobre bitcoin. Son externos y no están verificados uno por uno. Si GDELT no responde, la lista queda vacía.'],
      ['Ventanas', 'El número junto a EN VIVO cuenta las ventanas guardadas.'],
      ['Fuente del precio', 'El stream directo de Chainlink pide credenciales de pago. 5TC usa el historial TWAP de 60 segundos que Polymarket publica, y lo dice aquí.'],
    ];
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(color: panel, borderRadius: BorderRadius.circular(8), border: Border.all(color: line)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('Learn', style: GoogleFonts.inter(fontSize: 20, fontWeight: FontWeight.w600)),
          const SizedBox(height: 8),
          ...items.map((item) => Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(item[0], style: const TextStyle(fontWeight: FontWeight.w600)),
                  Text(item[1], style: const TextStyle(color: muted, height: 1.35)),
                ]),
              )),
        ],
      ),
    );
  }
}

class CommentBox extends StatefulWidget {
  const CommentBox({super.key});
  @override
  State<CommentBox> createState() => _CommentBoxState();
}

class _CommentBoxState extends State<CommentBox> {
  final controller = TextEditingController();
  String status = '';

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(color: panel, borderRadius: BorderRadius.circular(8), border: Border.all(color: line)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('Comentarios'),
          TextField(controller: controller, maxLines: 3, decoration: const InputDecoration(hintText: 'Escribe un comentario')),
          const SizedBox(height: 8),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: cyan, foregroundColor: bg),
            onPressed: () async {
              final message = controller.text.trim();
              if (message.length < 12) {
                setState(() => status = 'El comentario necesita al menos 12 caracteres.');
                return;
              }
              try {
                final res = await http.post(
                  Uri.parse('/api/comments'),
                  headers: {'content-type': 'application/json'},
                  body: jsonEncode({'name': '', 'email': '', 'message': message, 'website': ''}),
                );
                setState(() => status = res.statusCode < 300 ? 'Comentario enviado.' : 'No se pudo enviar.');
              } catch (_) {
                setState(() => status = 'No se pudo enviar.');
              }
            },
            child: const Text('Enviar comentario'),
          ),
          if (status.isNotEmpty) Text(status, style: const TextStyle(color: muted)),
        ],
      ),
    );
  }
}

class _GridPainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = const Color(0xB3B4D2E6)
      ..strokeWidth = 1;
    for (double x = 0; x <= size.width; x += 8) {
      canvas.drawLine(Offset(x, 0), Offset(x, size.height), paint);
    }
    for (double y = 0; y <= size.height; y += 8) {
      canvas.drawLine(Offset(0, y), Offset(size.width, y), paint);
    }
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

String _clock(int seconds) {
  final safe = seconds < 0 ? 0 : seconds;
  final m = (safe ~/ 60).toString().padLeft(2, '0');
  final s = (safe % 60).toString().padLeft(2, '0');
  return '$m:$s';
}

String _cents(dynamic value) {
  if (value is! num) return '—';
  return '${(value * 100).toStringAsFixed(1)}¢';
}

String _money(dynamic value) {
  final number = value is num ? value.toDouble() : double.tryParse('$value');
  if (number == null || !number.isFinite) return '—';
  return number.toStringAsFixed(2);
}

String _when(dynamic value) {
  final parsed = DateTime.tryParse(value?.toString() ?? '');
  if (parsed == null) return value?.toString() ?? '';
  final local = parsed.toLocal();
  final dd = local.day.toString().padLeft(2, '0');
  final mm = local.month.toString().padLeft(2, '0');
  final hh = local.hour.toString().padLeft(2, '0');
  final min = local.minute.toString().padLeft(2, '0');
  return '$dd/$mm $hh:$min';
}
