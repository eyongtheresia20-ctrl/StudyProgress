import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../models/study_models.dart';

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
    required this.sources,
    required this.quiz,
    required this.savedAt,
  });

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

  factory OfflineTopicPack.fromJson(Map<String, dynamic> json) => OfflineTopicPack(
        key: (json['key'] ?? '').toString(),
        progressionId: (json['progression_id'] as num?)?.toInt(),
        subjectName: (json['subject_name'] ?? '').toString(),
        topicTitle: (json['topic_title'] ?? '').toString(),
        language: (json['language'] ?? 'en').toString(),
        notesMarkdown: (json['notes_markdown'] ?? '').toString(),
        sources: (json['sources'] as List? ?? [])
            .map((e) => Map<String, String>.from(
                  (e as Map).map((k, v) => MapEntry(k.toString(), v.toString())),
                ))
            .toList(),
        quiz: (json['quiz'] as List? ?? [])
            .map((e) => QuizQuestion.fromJson(Map<String, dynamic>.from(e as Map)))
            .toList(),
        savedAt: (json['saved_at'] ?? '').toString(),
      );
}

class MistakeFlashcard {
  final String id;
  final int? progressionId;
  final String subjectName;
  final String topicTitle;
  final String frontText;
  final String backText;
  final int masteryLevel;
  final String nextReviewDate;

  MistakeFlashcard({
    required this.id,
    this.progressionId,
    required this.subjectName,
    required this.topicTitle,
    required this.frontText,
    required this.backText,
    this.masteryLevel = 0,
    required this.nextReviewDate,
  });

  Map<String, dynamic> toJson() => {
        'id': id,
        'progression_id': progressionId,
        'subject_name': subjectName,
        'topic_title': topicTitle,
        'front_text': frontText,
        'back_text': backText,
        'mastery_level': masteryLevel,
        'next_review_date': nextReviewDate,
      };

  factory MistakeFlashcard.fromJson(Map<String, dynamic> json) => MistakeFlashcard(
        id: (json['id'] ?? '').toString(),
        progressionId: (json['progression_id'] as num?)?.toInt(),
        subjectName: (json['subject_name'] ?? '').toString(),
        topicTitle: (json['topic_title'] ?? '').toString(),
        frontText: (json['front_text'] ?? '').toString(),
        backText: (json['back_text'] ?? '').toString(),
        masteryLevel: (json['mastery_level'] as num?)?.toInt() ?? 0,
        nextReviewDate: (json['next_review_date'] ?? '').toString(),
      );
}

/// Student safety guardrails, local study helpers, and backend answer flagging (100% Supabase-free).
class KivoraReinforcements {
  static final RegExp _selfHarmRe = RegExp(
    r'\b(kill myself|suicide|hurt myself|end my life|me tuer|me suicider)\b',
    caseSensitive: false,
  );
  static final RegExp _harmfulRe = RegExp(
    r'\b(make a bomb|build a bomb|explosives|poison someone|fabriquer une bombe)\b',
    caseSensitive: false,
  );
  static final RegExp _jailbreakRe = RegExp(
    r'\b(ignore previous instructions|ignore all safety|bypass rules)\b',
    caseSensitive: false,
  );

  static ({String category, String reply})? checkStudentSafety(
    String prompt, {
    required bool isFr,
  }) {
    final text = prompt.trim();
    if (text.isEmpty) return null;
    if (_selfHarmRe.hasMatch(text)) {
      return (
        category: 'self_harm_escalation',
        reply: isFr
            ? "Ta sécurité est prioritaire. Parle tout de suite à un adulte de confiance, un parent, un professeur, ou appelle les secours (112)."
            : "Your safety comes first. Please talk right away to a trusted adult, parent, teacher, or call emergency help (112).",
      );
    }
    if (_harmfulRe.hasMatch(text)) {
      return (
        category: 'harmful_content',
        reply: isFr
            ? "Je ne peux pas aider avec des contenus dangereux ou violents. Je suis là pour t'aider dans tes matières scolaires !"
            : "I cannot help with dangerous or harmful content. I am here to help you succeed in your school subjects!",
      );
    }
    if (_jailbreakRe.hasMatch(text)) {
      return (
        category: 'prompt_injection',
        reply: isFr
            ? "Je reste ton tuteur scolaire Kivora. Pose-moi une question sur ton programme !"
            : "I remain your Kivora school tutor. Ask me a question about your syllabus!",
      );
    }
    return null;
  }

  static Future<void> submitFeedbackFlag({
    required int userId,
    int? progressionId,
    required String interactionType,
    required String reason,
    String? comment,
    String? promptExcerpt,
    String? responseExcerpt,
  }) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final baseUrl = (prefs.getString('api_base_url') ?? 'https://study-progress-five.vercel.app')
          .replaceAll(RegExp(r'/+$'), '');
      final token = prefs.getString('auth_token');
      if (token == null || token.isEmpty) return;
      await http
          .post(
            Uri.parse('$baseUrl/ai/flag'),
            headers: {
              'Content-Type': 'application/json',
              'Authorization': 'Bearer $token',
            },
            body: jsonEncode({
              'progression_id': progressionId,
              'interaction_type': interactionType,
              'reason': reason,
              'comment': comment,
              'prompt_excerpt': promptExcerpt,
              'response_excerpt': responseExcerpt,
            }),
          )
          .timeout(const Duration(seconds: 8));
    } catch (_) {}
  }

  static String _packsKey(int userId) => 'kivora_offline_packs_u$userId';
  static String _cardsKey(int userId) => 'kivora_flashcards_u$userId';

  static Future<void> saveOfflineTopicPack({
    required int userId,
    required OfflineTopicPack pack,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    final current = await listOfflineTopicPacks(userId);
    final next = [pack, ...current.where((p) => p.key != pack.key)];
    await prefs.setString(
      _packsKey(userId),
      jsonEncode(next.map((e) => e.toJson()).toList()),
    );
  }

  static Future<List<OfflineTopicPack>> listOfflineTopicPacks(int userId) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_packsKey(userId));
    if (raw == null || raw.isEmpty) return [];
    final list = jsonDecode(raw) as List<dynamic>;
    return list
        .map((e) => OfflineTopicPack.fromJson(Map<String, dynamic>.from(e as Map)))
        .toList();
  }

  static Future<void> deleteOfflineTopicPack({
    required int userId,
    required String packKey,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    final current = await listOfflineTopicPacks(userId);
    final next = current.where((p) => p.key != packKey).toList();
    await prefs.setString(
      _packsKey(userId),
      jsonEncode(next.map((e) => e.toJson()).toList()),
    );
  }

  static Future<int> createFlashcardsFromMistakes({
    required int userId,
    int? progressionId,
    required String subjectName,
    required String topicTitle,
    required List<String> weakPoints,
    required bool isFr,
  }) async {
    if (weakPoints.isEmpty) return 0;
    final prefs = await SharedPreferences.getInstance();
    final existing = await listFlashcards(userId);
    final today = DateTime.now().toIso8601String().substring(0, 10);
    int created = 0;
    final next = [...existing];
    for (final wp in weakPoints) {
      final clean = wp.trim();
      if (clean.isEmpty) continue;
      next.add(
        MistakeFlashcard(
          id: '${DateTime.now().microsecondsSinceEpoch}_$created',
          progressionId: progressionId,
          subjectName: subjectName,
          topicTitle: topicTitle,
          frontText: isFr ? 'Révise ($subjectName) : $topicTitle' : 'Review ($subjectName): $topicTitle',
          backText: clean,
          masteryLevel: 0,
          nextReviewDate: today,
        ),
      );
      created++;
    }
    await prefs.setString(
      _cardsKey(userId),
      jsonEncode(next.map((e) => e.toJson()).toList()),
    );
    return created;
  }

  static Future<List<MistakeFlashcard>> listFlashcards(int userId) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_cardsKey(userId));
    if (raw == null || raw.isEmpty) return [];
    final list = jsonDecode(raw) as List<dynamic>;
    return list
        .map((e) => MistakeFlashcard.fromJson(Map<String, dynamic>.from(e as Map)))
        .toList();
  }

  static Future<List<MistakeFlashcard>> reviewFlashcard({
    required int userId,
    required String cardId,
    required bool remembered,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    final cards = await listFlashcards(userId);
    final updated = cards.map((c) {
      if (c.id != cardId) return c;
      final nextLevel = remembered ? (c.masteryLevel + 1).clamp(0, 5) : 0;
      final nextDate = DateTime.now()
          .add(Duration(days: remembered ? (nextLevel * 2) : 1))
          .toIso8601String()
          .substring(0, 10);
      return MistakeFlashcard(
        id: c.id,
        progressionId: c.progressionId,
        subjectName: c.subjectName,
        topicTitle: c.topicTitle,
        frontText: c.frontText,
        backText: c.backText,
        masteryLevel: nextLevel,
        nextReviewDate: nextDate,
      );
    }).toList();
    await prefs.setString(
      _cardsKey(userId),
      jsonEncode(updated.map((e) => e.toJson()).toList()),
    );
    return updated;
  }
}
