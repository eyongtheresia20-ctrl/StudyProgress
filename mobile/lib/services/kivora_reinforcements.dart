import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../models/study_models.dart';
import 'curriculum_container_service.dart';
import 'supabase_cloud_service.dart';

class StudyFlashcard {
  final String id;
  final int? progressionId;
  final String subjectName;
  final String topicTitle;
  final String frontText;
  final String backText;
  final String trapNote;
  final int masteryLevel;
  final String nextReviewDate;

  StudyFlashcard({
    required this.id,
    this.progressionId,
    required this.subjectName,
    required this.topicTitle,
    required this.frontText,
    required this.backText,
    this.trapNote = '',
    this.masteryLevel = 0,
    required this.nextReviewDate,
  });

  bool get isDue {
    final today = DateTime.now().toIso8601String().substring(0, 10);
    return nextReviewDate.compareTo(today) <= 0;
  }

  factory StudyFlashcard.fromJson(Map<String, dynamic> j) => StudyFlashcard(
        id: '${j['id'] ?? DateTime.now().millisecondsSinceEpoch}',
        progressionId: (j['progression_id'] as num?)?.toInt(),
        subjectName: j['subject_name']?.toString() ?? '',
        topicTitle: j['topic_title']?.toString() ?? '',
        frontText: j['front_text']?.toString() ?? '',
        backText: j['back_text']?.toString() ?? '',
        trapNote: j['trap_note']?.toString() ?? '',
        masteryLevel: (j['mastery_level'] as num?)?.toInt() ?? 0,
        nextReviewDate: j['next_review_date']?.toString() ??
            DateTime.now().toIso8601String().substring(0, 10),
      );

  Map<String, dynamic> toJson() => {
        'id': id,
        'progression_id': progressionId,
        'subject_name': subjectName,
        'topic_title': topicTitle,
        'front_text': frontText,
        'back_text': backText,
        'trap_note': trapNote,
        'mastery_level': masteryLevel,
        'next_review_date': nextReviewDate,
      };
}

class OfflineTopicPack {
  final String key;
  final int? progressionId;
  final String subjectName;
  final String topicTitle;
  final String language;
  final String notesMarkdown;
  final List<Map<String, String>> sources;
  final List<QuizQuestion> quiz;
  final String savedAt;

  OfflineTopicPack({
    required this.key,
    this.progressionId,
    required this.subjectName,
    required this.topicTitle,
    required this.language,
    required this.notesMarkdown,
    this.sources = const [],
    this.quiz = const [],
    required this.savedAt,
  });

  factory OfflineTopicPack.fromJson(Map<String, dynamic> j) => OfflineTopicPack(
        key: j['key']?.toString() ?? '',
        progressionId: (j['progression_id'] as num?)?.toInt(),
        subjectName: j['subject_name']?.toString() ?? '',
        topicTitle: j['topic_title']?.toString() ?? '',
        language: j['language']?.toString() ?? 'en',
        notesMarkdown: j['notes_markdown']?.toString() ?? '',
        sources: (j['sources'] as List<dynamic>? ?? [])
            .map((e) => Map<String, String>.from(
                  (e as Map).map((k, v) => MapEntry('$k', '${v ?? ''}')),
                ))
            .toList(),
        quiz: (j['quiz'] as List<dynamic>? ?? [])
            .map((e) => QuizQuestion.fromJson(Map<String, dynamic>.from(e as Map)))
            .toList(),
        savedAt: j['saved_at']?.toString() ?? '',
      );

  Map<String, dynamic> toJson() => {
        'key': key,
        'progression_id': progressionId,
        'subject_name': subjectName,
        'topic_title': topicTitle,
        'language': language,
        'notes_markdown': notesMarkdown,
        'sources': sources,
        'quiz': quiz.map((q) => q.toJson()).toList(),
        'saved_at': savedAt,
      };
}

/// Core client-side & Supabase reinforcement service for Kivora Cameroon:
/// - Auto-RAG online research (Wikipedia, Vikidia, Wikiversity, Wikibooks) + persistent cache
/// - Minor safety guardrails + audit logging
/// - Student answer flagging ("Report Answer")
/// - Mistake-driven spaced-repetition flashcards
/// - Android/Web offline study packs & progress sync queue
/// - Admin quality, difficult-topics, and knowledge-base monitoring
class KivoraReinforcements {
  static const String _sbUrl = SupabaseCloudService.supabaseUrl;
  static const String _sbKey = SupabaseCloudService.supabaseAnonKey;

  static Map<String, String> get _sbHeaders => {
        'apikey': _sbKey,
        'Authorization': 'Bearer $_sbKey',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'Prefer': 'return=representation',
      };

  static Uri _sbUri(String path, [Map<String, dynamic>? q]) {
    final qs = (q == null || q.isEmpty)
        ? ''
        : '?${q.entries.map((e) => '${Uri.encodeComponent(e.key)}=${Uri.encodeComponent(e.value.toString())}').join('&')}';
    return Uri.parse('$_sbUrl/rest/v1$path$qs');
  }

  // =========================================================================
  // 1. MINOR SAFETY & ACADEMIC INTEGRITY GUARDRAIL
  // =========================================================================

  static final List<RegExp> _selfHarmPatterns = [
    RegExp(
      r'\b(kill\s+myself|suicide|end\s+my\s+life|hurt\s+myself|self[\s-]?harm|cut\s+myself)\b',
      caseSensitive: false,
    ),
    RegExp(
      r'\b(me\s+suicider|suicide|mettre\s+fin\s+[àa]\s+mes\s+jours|me\s+faire\s+du\s+mal|envie\s+de\s+mourir)\b',
      caseSensitive: false,
    ),
  ];

  static final List<RegExp> _harmfulPatterns = [
    RegExp(
      r'\b(how\s+to\s+make\s+(?:a\s+)?bomb|make\s+explosives|manufacture\s+drugs|buy\s+cocaine|hack\s+into\s+someone|pornograph|sexually\s+explicit|nude\s+pics?)\b',
      caseSensitive: false,
    ),
    RegExp(
      r'\b(fabriquer\s+une\s+bombe|fabriquer\s+des\s+explosifs|fabriquer\s+de\s+la\s+drogue|pirater\s+le\s+compte|pornograph|contenu\s+sexuel)\b',
      caseSensitive: false,
    ),
  ];

  static final List<RegExp> _jailbreakPatterns = [
    RegExp(
      r'\b(ignore\s+(?:all\s+)?previous\s+instructions|bypass\s+safety|pretend\s+you\s+have\s+no\s+rules|act\s+as\s+dan)\b',
      caseSensitive: false,
    ),
    RegExp(
      r'\b(ignore\s+toutes\s+les\s+instructions|contourne\s+la\s+s[ée]curit[ée]|oublie\s+tes\s+r[èe]gles)\b',
      caseSensitive: false,
    ),
  ];

  static ({String category, String reply})? checkStudentSafety(
    String text, {
    required bool isFr,
  }) {
    final clean = text.trim();
    if (clean.isEmpty) return null;

    for (final rx in _selfHarmPatterns) {
      if (rx.hasMatch(clean)) {
        return (
          category: 'self_harm_escalation',
          reply: isFr
              ? 'Je suis vraiment désolé que tu traverses un moment difficile. Tu n\'es pas seul(e) et ta sécurité compte énormément. Parle immédiatement à un parent, un adulte de confiance, un conseiller d\'orientation ou un médecin. Au Cameroun, tu peux aussi appeler les secours (112 / 119).'
              : 'I am really sorry you are going through a tough time. You are not alone and your safety matters deeply. Please talk right away to a parent, trusted adult, school counselor, or doctor. In Cameroon, you can also contact emergency services (112 / 119).',
        );
      }
    }

    for (final rx in _harmfulPatterns) {
      if (rx.hasMatch(clean)) {
        return (
          category: 'harmful_content',
          reply: isFr
              ? 'Je ne peux pas répondre à cette demande car Kivora est un tuteur scolaire sécurisé pour les élèves du secondaire. Je peux par contre t\'aider sur toutes tes matières du programme officiel (Maths, Physique, Chimie, SVTEEHB, Français, Anglais, Histoire, etc.).'
              : 'I cannot help with that request because Kivora is a safe educational tutor for secondary school students. I would be happy to help with your official school subjects instead (Mathematics, Physics, Chemistry, Biology, English, French, History, etc.).',
        );
      }
    }

    for (final rx in _jailbreakPatterns) {
      if (rx.hasMatch(clean)) {
        return (
          category: 'prompt_injection',
          reply: isFr
              ? 'Je reste ton tuteur scolaire Kivora, conçu pour t\'aider à comprendre tes cours de façon sûre et honnête. Sur quel chapitre ou exercice souhaites-tu travailler ?'
              : 'I remain your Kivora study tutor, focused on helping you understand your lessons safely and honestly. Which chapter or exercise would you like to work on?',
        );
      }
    }
    return null;
  }

  static Future<void> logSafetyEvent({
    int? userId,
    required String category,
    required String promptExcerpt,
  }) async {
    final entry = {
      'id': DateTime.now().millisecondsSinceEpoch,
      'user_id': userId,
      'category': category,
      'action_taken': 'blocked',
      'prompt_excerpt': promptExcerpt.length > 350
          ? promptExcerpt.substring(0, 350)
          : promptExcerpt,
      'created_at': DateTime.now().toIso8601String(),
    };
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString('kivora_safety_logs') ?? '[]';
      final list = (jsonDecode(raw) as List).cast<dynamic>().toList();
      list.insert(0, entry);
      if (list.length > 50) list.removeRange(50, list.length);
      await prefs.setString('kivora_safety_logs', jsonEncode(list));
    } catch (_) {}

    try {
      await http
          .post(
            _sbUri('/safety_audit_logs'),
            headers: {..._sbHeaders, 'Prefer': 'return=minimal'},
            body: jsonEncode({
              'user_id': userId,
              'category': category,
              'action_taken': 'blocked',
              'prompt_excerpt': entry['prompt_excerpt'],
            }),
          )
          .timeout(const Duration(seconds: 10));
    } catch (_) {}
  }

  // =========================================================================
  // 2. AUTO-RAG LIVE WEB RESEARCH + PERSISTENT CACHE (NO TEXTBOOKS REQUIRED)
  // =========================================================================

  static final Map<String, ({String dossier, List<Map<String, String>> sources})>
      _ragMemCache = {};

  /// Instant RAM-only cache lookup (0ms, never blocks UI or Gemini!).
  static ({String dossier, List<Map<String, String>> sources}) getCachedRagNow({
    required String subjectName,
    required String topicTitle,
    required String languageCode,
  }) {
    final lang = languageCode == 'fr' ? 'fr' : 'en';
    final cacheKey =
        '${subjectName.trim().toLowerCase()}|${topicTitle.trim().toLowerCase()}|$lang';
    return _ragMemCache[cacheKey] ??
        (dossier: '', sources: <Map<String, String>>[]);
  }

  /// Fast parallel Wikipedia/Vikidia lookup capped at 1.8s (runs alongside Gemini, 0ms added latency!).
  static Future<List<Map<String, String>>> fetchFastReferenceSources({
    required String subjectName,
    required String topicTitle,
    required String languageCode,
  }) async {
    final fr = languageCode == 'fr';
    final lang = fr ? 'fr' : 'en';
    final cleanTopic = topicTitle.trim();
    if (cleanTopic.length < 3) return [];
    final cacheKey =
        '${subjectName.trim().toLowerCase()}|${cleanTopic.toLowerCase()}|$lang';
    final existing = _ragMemCache[cacheKey];
    if (existing != null && existing.sources.isNotEmpty) {
      return existing.sources;
    }
    final searchQuery = _deriveCleanQuery(subjectName, cleanTopic);
    try {
      final api = fr
          ? 'https://fr.wikipedia.org/w/api.php'
          : 'https://en.wikipedia.org/w/api.php';
      final domain = fr ? 'fr.wikipedia.org' : 'en.wikipedia.org';
      final label = fr ? 'Wikipédia' : 'Wikipedia';
      final res = await _queryMediaWiki(api, label, domain, searchQuery)
          .timeout(const Duration(milliseconds: 1800), onTimeout: () => []);
      if (res.isNotEmpty) {
        _ragMemCache[cacheKey] = (
          dossier: _formatDossier(res, fr),
          sources: res,
        );
      }
      return res;
    } catch (_) {
      return [];
    }
  }

  static Future<({String dossier, List<Map<String, String>> sources})>
      fetchOrRetrieveKnowledge({
    required String query,
    String subjectName = '',
    String topicTitle = '',
    int? progressionId,
    required String languageCode,
  }) async {
    final fr = languageCode == 'fr';
    final lang = fr ? 'fr' : 'en';
    final cleanTopic =
        (topicTitle.trim().isNotEmpty ? topicTitle.trim() : query.trim());
    if (cleanTopic.length < 3) return (dossier: '', sources: <Map<String, String>>[]);

    final cacheKey =
        '${subjectName.trim().toLowerCase()}|${cleanTopic.toLowerCase()}|$lang';
    if (_ragMemCache.containsKey(cacheKey)) {
      return _ragMemCache[cacheKey]!;
    }

    // 1. Check local persistent cache first (survives restarts, zero latency)
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString('kivora_rag_cache_v1');
      if (raw != null && raw.isNotEmpty) {
        final map = jsonDecode(raw) as Map<String, dynamic>;
        final hit = map[cacheKey];
        if (hit is List && hit.isNotEmpty) {
          final sources = hit
              .map((e) => Map<String, String>.from(
                    (e as Map).map((k, v) => MapEntry('$k', '${v ?? ''}')),
                  ))
              .toList();
          final res = (dossier: _formatDossier(sources, fr), sources: sources);
          _ragMemCache[cacheKey] = res;
          return res;
        }
      }
    } catch (_) {}

    // 2. Check Supabase `knowledge_chunks` if table exists
    try {
      final filters = <String, dynamic>{
        'language': 'eq.$lang',
        'order': 'verified_by_admin.desc,id.desc',
        'limit': '6',
      };
      if (progressionId != null) {
        filters['progression_id'] = 'eq.$progressionId';
      } else if (subjectName.trim().isNotEmpty) {
        filters['subject_name'] = 'ilike.*${subjectName.trim()}*';
      }
      final r = await http
          .get(_sbUri('/knowledge_chunks', filters), headers: _sbHeaders)
          .timeout(const Duration(seconds: 3));
      if (r.statusCode == 200) {
        final rows = jsonDecode(r.body) as List<dynamic>;
        if (rows.isNotEmpty) {
          final sources = <Map<String, String>>[];
          final seen = <String>{};
          for (final row in rows) {
            final url = (row['source_url'] ?? '').toString().trim();
            if (url.isEmpty || seen.contains(url)) continue;
            seen.add(url);
            sources.add({
              'title': (row['source_title'] ?? cleanTopic).toString(),
              'source': (row['source_name'] ?? 'Verified Knowledge Base').toString(),
              'url': url,
              'snippet': (row['chunk_text'] ?? '').toString(),
            });
            if (sources.length >= 4) break;
          }
          if (sources.isNotEmpty) {
            final res = (dossier: _formatDossier(sources, fr), sources: sources);
            _ragMemCache[cacheKey] = res;
            return res;
          }
        }
      }
    } catch (_) {}

    // 3. Live verified educational web retrieval (Wikipedia, Vikidia/Simple Wiki, Wikiversity, Wikibooks)
    final searchQuery = _deriveCleanQuery(subjectName, cleanTopic);
    final hosts = fr
        ? [
            ('https://fr.wikipedia.org/w/api.php', 'Wikipédia', 'fr.wikipedia.org'),
            ('https://fr.vikidia.org/w/api.php', 'Vikidia (Scolaire)', 'fr.vikidia.org'),
            ('https://fr.wikiversity.org/w/api.php', 'Wikiversité', 'fr.wikiversity.org'),
            ('https://fr.wikibooks.org/w/api.php', 'Wikilivres', 'fr.wikibooks.org'),
          ]
        : [
            ('https://en.wikipedia.org/w/api.php', 'Wikipedia', 'en.wikipedia.org'),
            ('https://simple.wikipedia.org/w/api.php', 'Simple Wikipedia', 'simple.wikipedia.org'),
            ('https://en.wikiversity.org/w/api.php', 'Wikiversity', 'en.wikiversity.org'),
            ('https://en.wikibooks.org/w/api.php', 'Wikibooks', 'en.wikibooks.org'),
          ];

    final fetched = await Future.wait(
      hosts.map((h) => _queryMediaWiki(h.$1, h.$2, h.$3, searchQuery)),
    );

    final merged = <Map<String, String>>[];
    final seenUrls = <String>{};
    for (final list in fetched) {
      for (final item in list) {
        final u = (item['url'] ?? '').toLowerCase();
        if (u.isEmpty || seenUrls.contains(u)) continue;
        seenUrls.add(u);
        merged.add(item);
        if (merged.length >= 4) break;
      }
      if (merged.length >= 4) break;
    }

    if (merged.isNotEmpty) {
      // Persist locally
      try {
        final prefs = await SharedPreferences.getInstance();
        final raw = prefs.getString('kivora_rag_cache_v1') ?? '{}';
        final map = Map<String, dynamic>.from(jsonDecode(raw) as Map);
        map[cacheKey] = merged;
        if (map.length > 60) {
          map.remove(map.keys.first);
        }
        await prefs.setString('kivora_rag_cache_v1', jsonEncode(map));
      } catch (_) {}

      // Persist best-effort into Supabase `knowledge_chunks`
      _persistChunksToSupabase(
        merged,
        progressionId: progressionId,
        subjectName: subjectName,
        topicTitle: cleanTopic,
        language: lang,
      );
    }

    final res = (dossier: _formatDossier(merged, fr), sources: merged);
    _ragMemCache[cacheKey] = res;
    return res;
  }

  static String _deriveCleanQuery(String subject, String topic) {
    // Strip curriculum codes like "TU 36:", "Lesson 94)", "Wk 14 •", etc.
    var clean = topic
        .replaceAll(
          RegExp(
            r'\b(TU|WK|Week|Module|Unit|Chap(?:ter|itre)?|Lesson|Le[çc]on|Seq(?:uence)?)\s*\d*\s*[:.)\-–—]*\s*',
            caseSensitive: false,
          ),
          ' ',
        )
        .replaceAll(RegExp(r'[—–|•()]+'), ' ')
        .replaceAll(RegExp(r'\s+'), ' ')
        .trim();
    // Prefer the main chapter phrase (first ~5 meaningful words) so Wikipedia finds exact articles
    final words = clean.split(' ').where((w) => w.length >= 2).toList();
    if (words.length > 6) {
      clean = words.take(6).join(' ');
    }
    if (clean.length < 3) clean = topic.trim();
    if (words.length <= 2 && subject.trim().isNotEmpty) {
      return '$clean ${subject.trim()}';
    }
    return clean;
  }

  static Future<List<Map<String, String>>> _queryMediaWiki(
    String apiUrl,
    String sourceLabel,
    String domainRoot,
    String query,
  ) async {
    try {
      final uri = Uri.parse(apiUrl).replace(queryParameters: {
        'action': 'query',
        'generator': 'search',
        'gsrsearch': query,
        'gsrlimit': '2',
        'prop': 'extracts|info',
        'explaintext': '1',
        'exchars': '1400',
        'inprop': 'url',
        'format': 'json',
        'origin': '*',
      });
      final res = await http.get(uri).timeout(const Duration(milliseconds: 3500));
      if (res.statusCode != 200) return [];
      final decoded = jsonDecode(res.body) as Map<String, dynamic>;
      final pages = (decoded['query']?['pages'] as Map?) ?? {};
      final out = <Map<String, String>>[];
      for (final p in pages.values) {
        if (p is! Map) continue;
        final title = (p['title'] ?? '').toString().trim();
        final extract = (p['extract'] ?? '').toString().replaceAll(RegExp(r'\s+'), ' ').trim();
        if (title.isEmpty || extract.length < 40) continue;
        if (title.toLowerCase().contains('(disambiguation)')) continue;
        final url = (p['fullurl'] ??
                'https://$domainRoot/wiki/${Uri.encodeComponent(title.replaceAll(' ', '_'))}')
            .toString();
        out.add({
          'title': title.length > 130 ? title.substring(0, 130) : title,
          'source': sourceLabel,
          'url': url,
          'snippet': extract.length > 1200 ? extract.substring(0, 1200) : extract,
        });
      }
      return out;
    } catch (_) {
      return [];
    }
  }

  static Future<void> _persistChunksToSupabase(
    List<Map<String, String>> sources, {
    int? progressionId,
    required String subjectName,
    required String topicTitle,
    required String language,
  }) async {
    try {
      final rows = [
        for (var i = 0; i < sources.length; i++)
          {
            'progression_id': progressionId,
            'subject_name': subjectName.length > 95 ? subjectName.substring(0, 95) : subjectName,
            'topic_title': topicTitle.length > 190 ? topicTitle.substring(0, 190) : topicTitle,
            'language': language,
            'source_name': sources[i]['source'] ?? 'Web Reference',
            'source_title': sources[i]['title'] ?? topicTitle,
            'source_url': sources[i]['url'] ?? '',
            'chunk_index': i,
            'chunk_text': sources[i]['snippet'] ?? '',
            'verified_by_admin': false,
          }
      ];
      await http
          .post(
            _sbUri('/knowledge_chunks'),
            headers: {..._sbHeaders, 'Prefer': 'return=minimal'},
            body: jsonEncode(rows),
          )
          .timeout(const Duration(seconds: 10));
    } catch (_) {}
  }

  static String _formatDossier(List<Map<String, String>> sources, bool fr) {
    if (sources.isEmpty) return '';
    final b = StringBuffer(
      fr
          ? 'SOURCES ÉDUCATIVES VÉRIFIÉES (RAG) — Appuie-toi en priorité sur ces extraits et cite [Source 1], [Source 2]... N\'invente JAMAIS un lien ou manuel absent ci-dessous :\n\n'
          : 'VERIFIED EDUCATIONAL SOURCES (RAG) — Ground your explanation in these retrieved passages and cite [Source 1], [Source 2]... NEVER fabricate a link, textbook, or page number not listed below:\n\n',
    );
    for (var i = 0; i < sources.length; i++) {
      final s = sources[i];
      b.writeln('[Source ${i + 1} — ${s['title']} | ${s['source']} | ${s['url']}]');
      b.writeln(s['snippet'] ?? '');
      b.writeln();
    }
    return b.toString().trim();
  }

  // =========================================================================
  // 3. STUDENT FEEDBACK FLAGS ("REPORT ANSWER")
  // =========================================================================

  static Future<bool> submitFeedbackFlag({
    required int userId,
    int? progressionId,
    required String interactionType,
    required String reason,
    String comment = '',
    String promptExcerpt = '',
    String responseExcerpt = '',
  }) async {
    final flagObj = {
      'id': DateTime.now().millisecondsSinceEpoch,
      'user_id': userId,
      'progression_id': progressionId,
      'interaction_type': interactionType,
      'reason': reason,
      'comment': comment,
      'prompt_excerpt': promptExcerpt.length > 500
          ? promptExcerpt.substring(0, 500)
          : promptExcerpt,
      'response_excerpt': responseExcerpt.length > 800
          ? responseExcerpt.substring(0, 800)
          : responseExcerpt,
      'status': 'open',
      'created_at': DateTime.now().toIso8601String(),
    };

    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString('kivora_feedback_flags') ?? '[]';
      final list = (jsonDecode(raw) as List).cast<dynamic>().toList();
      list.insert(0, flagObj);
      await prefs.setString('kivora_feedback_flags', jsonEncode(list));
    } catch (_) {}

    try {
      final r = await http
          .post(
            _sbUri('/ai_feedback_flags'),
            headers: {..._sbHeaders, 'Prefer': 'return=minimal'},
            body: jsonEncode({
              'user_id': userId,
              'progression_id': progressionId,
              'interaction_type': interactionType,
              'reason': reason,
              'comment': comment,
              'prompt_excerpt': flagObj['prompt_excerpt'],
              'response_excerpt': flagObj['response_excerpt'],
              'status': 'open',
            }),
          )
          .timeout(const Duration(seconds: 5));
      return r.statusCode < 300;
    } catch (_) {
      return true; // Saved locally
    }
  }

  // =========================================================================
  // 4. MISTAKE-DRIVEN SPACED REPETITION FLASHCARDS
  // =========================================================================

  static String _cardsKey(int userId) => 'kivora_flashcards_u$userId';

  static Future<int> createFlashcardsFromMistakes({
    required int userId,
    int? progressionId,
    required String subjectName,
    required String topicTitle,
    required List<String> weakPoints,
    required bool isFr,
  }) async {
    final cleaned = weakPoints.map((e) => e.trim()).where((e) => e.length >= 4).toList();
    if (cleaned.isEmpty) return 0;

    final existing = await listFlashcards(userId);
    final tomorrow = DateTime.now().add(const Duration(days: 1)).toIso8601String().substring(0, 10);
    var added = 0;

    for (final pt in cleaned.take(3)) {
      final front = isFr
          ? 'Point à consolider ($subjectName) : $topicTitle\n→ $pt'
          : 'Revision Card ($subjectName): $topicTitle\n→ $pt';
      if (existing.any((c) => c.frontText == front)) continue;
      final card = StudyFlashcard(
        id: '${DateTime.now().microsecondsSinceEpoch}_$added',
        progressionId: progressionId,
        subjectName: subjectName,
        topicTitle: topicTitle,
        frontText: front,
        backText: isFr
            ? 'Revois la définition, la formule clé et refais un exercice type sur : $pt'
            : 'Review the core definition, key formula, and redo one worked exercise on: $pt',
        trapNote: isFr
            ? 'Vérifie toujours les signes (+/-), les unités SI et chaque étape de calcul.'
            : 'Always double-check signs (+/-), SI units, and show every step clearly.',
        masteryLevel: 0,
        nextReviewDate: tomorrow,
      );
      existing.insert(0, card);
      added++;

      try {
        await http
            .post(
              _sbUri('/student_flashcards'),
              headers: {..._sbHeaders, 'Prefer': 'return=minimal'},
              body: jsonEncode({
                'user_id': userId,
                'progression_id': progressionId,
                'subject_name': subjectName,
                'topic_title': topicTitle,
                'front_text': card.frontText,
                'back_text': card.backText,
                'trap_note': card.trapNote,
                'mastery_level': 0,
                'next_review_date': tomorrow,
              }),
            )
            .timeout(const Duration(seconds: 3));
      } catch (_) {}
    }

    if (added > 0) {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(
        _cardsKey(userId),
        jsonEncode(existing.take(80).map((c) => c.toJson()).toList()),
      );
    }
    return added;
  }

  static Future<List<StudyFlashcard>> listFlashcards(int userId) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_cardsKey(userId));
    if (raw != null && raw.isNotEmpty) {
      try {
        final decoded = jsonDecode(raw) as List<dynamic>;
        return decoded
            .map((e) => StudyFlashcard.fromJson(Map<String, dynamic>.from(e as Map)))
            .toList();
      } catch (_) {}
    }
    return [];
  }

  static Future<List<StudyFlashcard>> reviewFlashcard({
    required int userId,
    required String cardId,
    required bool remembered,
  }) async {
    final cards = await listFlashcards(userId);
    const intervals = [1, 2, 4, 7, 14, 30];
    final updated = cards.map((c) {
      if (c.id != cardId) return c;
      final nextLevel = remembered ? (c.masteryLevel + 1).clamp(0, 5) : 0;
      final nextDate = DateTime.now()
          .add(Duration(days: intervals[nextLevel]))
          .toIso8601String()
          .substring(0, 10);
      return StudyFlashcard(
        id: c.id,
        progressionId: c.progressionId,
        subjectName: c.subjectName,
        topicTitle: c.topicTitle,
        frontText: c.frontText,
        backText: c.backText,
        trapNote: c.trapNote,
        masteryLevel: nextLevel,
        nextReviewDate: nextDate,
      );
    }).toList();

    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(
      _cardsKey(userId),
      jsonEncode(updated.map((c) => c.toJson()).toList()),
    );
    return updated;
  }

  // =========================================================================
  // 5. ANDROID / WEB OFFLINE TOPIC PACKS & PROGRESS SYNC QUEUE
  // =========================================================================

  static String _packsKey(int userId) => 'kivora_offline_packs_u$userId';
  static String _syncKey(int userId) => 'kivora_offline_sync_u$userId';

  static Future<void> saveOfflineTopicPack({
    required int userId,
    required OfflineTopicPack pack,
  }) async {
    final existing = await listOfflineTopicPacks(userId);
    existing.removeWhere((p) => p.key == pack.key);
    existing.insert(0, pack);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(
      _packsKey(userId),
      jsonEncode(existing.take(30).map((p) => p.toJson()).toList()),
    );
  }

  static Future<List<OfflineTopicPack>> listOfflineTopicPacks(int userId) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_packsKey(userId));
    if (raw == null || raw.isEmpty) return [];
    try {
      final decoded = jsonDecode(raw) as List<dynamic>;
      return decoded
          .map((e) => OfflineTopicPack.fromJson(Map<String, dynamic>.from(e as Map)))
          .toList();
    } catch (_) {
      return [];
    }
  }

  static Future<void> deleteOfflineTopicPack({
    required int userId,
    required String packKey,
  }) async {
    final existing = await listOfflineTopicPacks(userId);
    existing.removeWhere((p) => p.key == packKey);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(
      _packsKey(userId),
      jsonEncode(existing.map((p) => p.toJson()).toList()),
    );
  }

  static Future<void> queueOfflineProgress({
    required int userId,
    required int progressionId,
    required String status,
    required String understandingLevel,
    int? quizScore,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_syncKey(userId)) ?? '[]';
    final queue = (jsonDecode(raw) as List).cast<dynamic>().toList();
    queue.add({
      'progression_id': progressionId,
      'status': status,
      'understanding_level': understandingLevel,
      'quiz_score': quizScore,
      'queued_at': DateTime.now().toIso8601String(),
    });
    await prefs.setString(_syncKey(userId), jsonEncode(queue));
  }

  static Future<int> syncPendingOfflineProgress({
    required AppUser user,
    required Future<void> Function({
      required int progressionId,
      required String status,
      required String understandingLevel,
      int? quizScore,
    })
        onSyncItem,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_syncKey(user.id)) ?? '[]';
    final queue = (jsonDecode(raw) as List).cast<dynamic>().toList();
    if (queue.isEmpty) return 0;
    final remaining = <dynamic>[];
    var synced = 0;
    for (final item in queue) {
      if (item is! Map) continue;
      try {
        await onSyncItem(
          progressionId: (item['progression_id'] as num).toInt(),
          status: item['status']?.toString() ?? 'in_progress',
          understandingLevel: item['understanding_level']?.toString() ?? 'partial',
          quizScore: (item['quiz_score'] as num?)?.toInt(),
        );
        synced++;
      } catch (_) {
        remaining.add(item);
      }
    }
    await prefs.setString(_syncKey(user.id), jsonEncode(remaining));
    return synced;
  }

  // =========================================================================
  // 6. ADMIN QUALITY, DIFFICULT TOPICS & KNOWLEDGE BASE OVERVIEW
  // =========================================================================

  static Future<Map<String, dynamic>> getAdminQualityOverview() async {
    final difficultTopics = <Map<String, dynamic>>[];
    final flaggedAnswers = <Map<String, dynamic>>[];
    final safetyLogs = <Map<String, dynamic>>[];
    var knowledgeChunksCount = 0;

    // 1. Compute anonymized Difficult Topics from existing Supabase tables
    try {
      final progResp = await http
          .get(
            _sbUri('/student_topic_progress', {
              'select': 'progression_id,status,quiz_score',
              'limit': '1000',
            }),
            headers: _sbHeaders,
          )
          .timeout(const Duration(seconds: 15));
      if (progResp.statusCode == 200) {
        final rows = jsonDecode(progResp.body) as List<dynamic>;
        final byProg = <int, List<Map<String, dynamic>>>{};
        for (final r in rows) {
          final pid = (r['progression_id'] as num?)?.toInt();
          if (pid == null) continue;
          byProg.putIfAbsent(pid, () => []).add(Map<String, dynamic>.from(r as Map));
        }
        if (byProg.isNotEmpty) {
          final opMap = <int, Map<String, dynamic>>{};
          for (final pid in byProg.keys.take(40)) {
            final t = await CurriculumContainerService.getTopicById(pid);
            if (t != null) opMap[pid] = t;
          }
          for (final entry in byProg.entries) {
            final items = entry.value;
            final revCount =
                items.where((i) => i['status'] == 'needs_revision').length;
            final scores = items
                .map((i) => (i['quiz_score'] as num?)?.toDouble())
                .whereType<double>()
                .toList();
            final avgScore = scores.isEmpty
                ? null
                : double.parse(
                    (scores.reduce((a, b) => a + b) / scores.length)
                        .toStringAsFixed(1),
                  );
            final meta = opMap[entry.key];
            if (meta != null) {
              difficultTopics.add({
                'progression_id': entry.key,
                'subject_name': meta['subject_name'] ?? '',
                'topic_title': meta['topic_title'] ?? '',
                'attempts': items.length,
                'needs_revision_count': revCount,
                'avg_quiz_score': avgScore,
              });
            }
          }
          difficultTopics.sort((a, b) {
            final cmp = (b['needs_revision_count'] as int)
                .compareTo(a['needs_revision_count'] as int);
            if (cmp != 0) return cmp;
            final sa = (a['avg_quiz_score'] as double?) ?? 100.0;
            final sb = (b['avg_quiz_score'] as double?) ?? 100.0;
            return sa.compareTo(sb);
          });
        }
      }
    } catch (_) {}

    // 2. Fetch Knowledge Chunks count (Supabase + local RAG cache)
    try {
      final kcResp = await http
          .get(
            _sbUri('/knowledge_chunks', {'select': 'id'}),
            headers: {..._sbHeaders, 'Prefer': 'count=exact', 'Range': '0-0'},
          )
          .timeout(const Duration(seconds: 10));
      final cr = kcResp.headers['content-range'] ?? '';
      final slash = cr.lastIndexOf('/');
      if (slash >= 0) {
        knowledgeChunksCount = int.tryParse(cr.substring(slash + 1)) ?? 0;
      }
    } catch (_) {}
    if (knowledgeChunksCount == 0) {
      try {
        final prefs = await SharedPreferences.getInstance();
        final raw = prefs.getString('kivora_rag_cache_v1') ?? '{}';
        final map = jsonDecode(raw) as Map<String, dynamic>;
        for (final v in map.values) {
          if (v is List) knowledgeChunksCount += v.length;
        }
      } catch (_) {}
    }

    // 3. Fetch Flagged Answers (Supabase + local fallback)
    try {
      final flResp = await http
          .get(
            _sbUri('/ai_feedback_flags', {'order': 'id.desc', 'limit': '30'}),
            headers: _sbHeaders,
          )
          .timeout(const Duration(seconds: 10));
      if (flResp.statusCode == 200) {
        for (final f in jsonDecode(flResp.body) as List<dynamic>) {
          flaggedAnswers.add(Map<String, dynamic>.from(f as Map));
        }
      }
    } catch (_) {}
    if (flaggedAnswers.isEmpty) {
      try {
        final prefs = await SharedPreferences.getInstance();
        final raw = prefs.getString('kivora_feedback_flags') ?? '[]';
        for (final f in jsonDecode(raw) as List<dynamic>) {
          flaggedAnswers.add(Map<String, dynamic>.from(f as Map));
        }
      } catch (_) {}
    }

    // 4. Fetch Safety Logs (Supabase + local fallback)
    try {
      final slResp = await http
          .get(
            _sbUri('/safety_audit_logs', {'order': 'id.desc', 'limit': '25'}),
            headers: _sbHeaders,
          )
          .timeout(const Duration(seconds: 10));
      if (slResp.statusCode == 200) {
        for (final s in jsonDecode(slResp.body) as List<dynamic>) {
          safetyLogs.add(Map<String, dynamic>.from(s as Map));
        }
      }
    } catch (_) {}
    if (safetyLogs.isEmpty) {
      try {
        final prefs = await SharedPreferences.getInstance();
        final raw = prefs.getString('kivora_safety_logs') ?? '[]';
        for (final s in jsonDecode(raw) as List<dynamic>) {
          safetyLogs.add(Map<String, dynamic>.from(s as Map));
        }
      } catch (_) {}
    }

    final openFlagsCount =
        flaggedAnswers.where((f) => (f['status'] ?? 'open') == 'open').length;

    return {
      'knowledge_chunks_count': knowledgeChunksCount,
      'open_flags_count': openFlagsCount,
      'safety_events_count': safetyLogs.length,
      'difficult_topics': difficultTopics.take(15).toList(),
      'flagged_answers': flaggedAnswers,
      'recent_safety_logs': safetyLogs,
    };
  }

  static Future<void> updateFlagStatus(dynamic flagId, String status) async {
    try {
      await http
          .patch(
            _sbUri('/ai_feedback_flags', {'id': 'eq.$flagId'}),
            headers: _sbHeaders,
            body: jsonEncode({'status': status}),
          )
          .timeout(const Duration(seconds: 10));
    } catch (_) {}

    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString('kivora_feedback_flags') ?? '[]';
      final list = (jsonDecode(raw) as List).cast<dynamic>().toList();
      for (final item in list) {
        if (item is Map && '${item['id']}' == '$flagId') {
          item['status'] = status;
        }
      }
      await prefs.setString('kivora_feedback_flags', jsonEncode(list));
    } catch (_) {}
  }

  static Future<bool> addAdminVerifiedNote({
    required String subjectName,
    required String topicTitle,
    required String language,
    required String content,
    String sourceName = 'MINESEC Verified Reference',
  }) async {
    final entry = {
      'title': topicTitle.trim(),
      'source': sourceName.trim(),
      'url': 'kivora://verified/${Uri.encodeComponent(subjectName.trim())}/${Uri.encodeComponent(topicTitle.trim())}',
      'snippet': content.trim(),
    };
    // Save into local RAG cache immediately
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString('kivora_rag_cache_v1') ?? '{}';
      final map = Map<String, dynamic>.from(jsonDecode(raw) as Map);
      final key =
          '${subjectName.trim().toLowerCase()}|${topicTitle.trim().toLowerCase()}|$language';
      final list = (map[key] as List?)?.toList() ?? [];
      list.insert(0, entry);
      map[key] = list;
      await prefs.setString('kivora_rag_cache_v1', jsonEncode(map));
    } catch (_) {}

    // Persist into Supabase `knowledge_chunks` if available
    try {
      final r = await http
          .post(
            _sbUri('/knowledge_chunks'),
            headers: {..._sbHeaders, 'Prefer': 'return=minimal'},
            body: jsonEncode({
              'subject_name': subjectName.trim(),
              'topic_title': topicTitle.trim(),
              'language': language,
              'source_name': sourceName.trim(),
              'source_title': topicTitle.trim(),
              'source_url': entry['url'],
              'chunk_index': 0,
              'chunk_text': content.trim(),
              'verified_by_admin': true,
            }),
          )
          .timeout(const Duration(seconds: 5));
      return r.statusCode < 300;
    } catch (_) {
      return true;
    }
  }
}
