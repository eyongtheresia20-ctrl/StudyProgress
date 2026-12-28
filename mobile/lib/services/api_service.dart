import 'dart:convert';
import 'package:http/http.dart' as http;

import '../models/study_models.dart';

/// 100% FastAPI + MongoDB + Curriculum Container API client (zero Supabase).
class ApiService {
  static const bool cloudOnly = false;

  String baseUrl;
  final String? token;
  final String languageCode;
  AppUser? currentUser;

  ApiService(
    this.baseUrl, {
    this.token,
    this.languageCode = 'en',
    this.currentUser,
  });

  Uri _uri(String path, [Map<String, String>? queryParams]) {
    final cleanBase = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    var uri = Uri.parse('$cleanBase$path');
    if (queryParams != null && queryParams.isNotEmpty) {
      uri = uri.replace(queryParameters: queryParams);
    }
    return uri;
  }

  Map<String, String> get _headers => {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'X-App-Language': languageCode,
        if (token != null && token!.isNotEmpty) 'Authorization': 'Bearer $token',
      };

  Future<Map<String, dynamic>> checkHealth() async {
    final res = await http
        .get(_uri('/health'), headers: _headers)
        .timeout(const Duration(seconds: 12));
    return _decodeMap(res);
  }

  // -------------------------------------------------------------------------
  // AUTH
  // -------------------------------------------------------------------------

  Future<(String, AppUser)> register({
    required String fullName,
    required String email,
    required String password,
    String role = 'student',
  }) async {
    final res = await http
        .post(
          _uri('/auth/register'),
          headers: _headers,
          body: jsonEncode({
            'full_name': fullName.trim(),
            'email': email.trim(),
            'password': password,
            'role': role,
          }),
        )
        .timeout(const Duration(seconds: 25));
    final map = _decodeMap(res);
    return (
      map['access_token'] as String,
      AppUser.fromJson(map['user'] as Map<String, dynamic>),
    );
  }

  Future<(String, AppUser)> login({
    required String email,
    required String password,
  }) async {
    final res = await http
        .post(
          _uri('/auth/login'),
          headers: _headers,
          body: jsonEncode({
            'email': email.trim(),
            'password': password,
          }),
        )
        .timeout(const Duration(seconds: 25));
    final map = _decodeMap(res);
    return (
      map['access_token'] as String,
      AppUser.fromJson(map['user'] as Map<String, dynamic>),
    );
  }

  Future<AppUser> getMe() async {
    final res = await http
        .get(_uri('/auth/me'), headers: _headers)
        .timeout(const Duration(seconds: 15));
    return AppUser.fromJson(_decodeMap(res));
  }

  Future<AppUser> updateProfile({
    String? fullName,
    String? email,
    String? currentPassword,
    String? newPassword,
  }) async {
    final res = await http
        .patch(
          _uri('/auth/profile'),
          headers: _headers,
          body: jsonEncode({
            if (fullName != null) 'full_name': fullName,
            if (email != null) 'email': email,
            if (currentPassword != null) 'current_password': currentPassword,
            if (newPassword != null) 'new_password': newPassword,
          }),
        )
        .timeout(const Duration(seconds: 20));
    return AppUser.fromJson(_decodeMap(res));
  }

  Future<bool> changePassword({
    required String oldPassword,
    required String newPassword,
  }) async {
    final res = await http
        .post(
          _uri('/auth/change-password'),
          headers: _headers,
          body: jsonEncode({
            'old_password': oldPassword,
            'new_password': newPassword,
          }),
        )
        .timeout(const Duration(seconds: 20));
    _decodeMap(res);
    return true;
  }

  // -------------------------------------------------------------------------
  // CURRICULUM & STUDENT HOME
  // -------------------------------------------------------------------------

  Future<List<Subsystem>> getSubsystems() async {
    final res = await http
        .get(_uri('/curriculum/subsystems'), headers: _headers)
        .timeout(const Duration(seconds: 20));
    return _decodeList(res)
        .map((e) => Subsystem.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<List<String>> getClassSubjects(int classId) async {
    final res = await http
        .get(_uri('/curriculum/classes/$classId/subjects'), headers: _headers)
        .timeout(const Duration(seconds: 20));
    return _decodeList(res).map((e) => e.toString()).toList();
  }

  Future<StudentProfile> saveQuestionnaire({
    String? fullName,
    required int subsystemId,
    required int classId,
    int? age,
    String? favouriteSubject,
    List<String>? offeredSubjects,
    List<String> difficultSubjects = const [],
    String? difficultyReason,
    List<String> hobbies = const [],
    String activityStyle = 'both',
    String learningStyle = 'practical_examples',
    String fallbackPreference = 'another_example',
    String exercisePreference = 'short_quizzes',
    String preferredStudyPeriod = 'evening',
    String? academicGoal,
    int dailyGoalMinutes = 60,
    int reminderHour = 18,
    int reminderMinute = 0,
    int weeklyProgramDay = 7,
    int weeklyProgramHour = 18,
    int weeklyProgramMinute = 0,
    int dailyProgramHour = 7,
    int dailyProgramMinute = 0,
  }) async {
    final res = await http
        .put(
          _uri('/curriculum/student/questionnaire'),
          headers: _headers,
          body: jsonEncode({
            if (fullName != null && fullName.trim().isNotEmpty) 'full_name': fullName.trim(),
            'subsystem_id': subsystemId,
            'class_id': classId,
            'age': age,
            'favourite_subject': favouriteSubject,
            'offered_subjects': offeredSubjects ?? const [],
            'difficult_subjects': difficultSubjects,
            'difficulty_reason': difficultyReason,
            'hobbies': hobbies,
            'activity_style': activityStyle,
            'learning_style': learningStyle,
            'fallback_preference': fallbackPreference,
            'exercise_preference': exercisePreference,
            'preferred_study_period': preferredStudyPeriod,
            'academic_goal': academicGoal,
            'daily_goal_minutes': dailyGoalMinutes,
            'reminder_hour': reminderHour,
            'reminder_minute': reminderMinute,
            'weekly_program_day': weeklyProgramDay,
            'weekly_program_hour': weeklyProgramHour,
            'weekly_program_minute': weeklyProgramMinute,
            'daily_program_hour': dailyProgramHour,
            'daily_program_minute': dailyProgramMinute,
          }),
        )
        .timeout(const Duration(seconds: 25));
    return StudentProfile.fromJson(_decodeMap(res));
  }

  Future<StudentHomeData> getStudentHome({AppUser? forUser}) async {
    final res = await http
        .get(_uri('/curriculum/student/home'), headers: _headers)
        .timeout(const Duration(seconds: 25));
    return StudentHomeData.fromJson(_decodeMap(res));
  }

  Future<StudentHomeData> updateTopicProgress({
    required int progressionId,
    required String status,
    required String understandingLevel,
    int? quizScore,
    String? weaknessNotes,
  }) async {
    final res = await http
        .post(
          _uri('/curriculum/student/progress'),
          headers: _headers,
          body: jsonEncode({
            'progression_id': progressionId,
            'status': status,
            'understanding_level': understandingLevel,
            if (quizScore != null) 'quiz_score': quizScore,
            if (weaknessNotes != null) 'weakness_notes': weaknessNotes,
          }),
        )
        .timeout(const Duration(seconds: 25));
    return StudentHomeData.fromJson(_decodeMap(res));
  }

  Future<List<OfficialProgression>> exploreTopics({
    int? subsystemId,
    int? classId,
    String? subjectName,
    String? query,
    int limit = 50,
  }) async {
    final params = <String, String>{'limit': '$limit'};
    if (subsystemId != null) params['subsystem_id'] = '$subsystemId';
    if (classId != null) params['class_id'] = '$classId';
    if (subjectName != null && subjectName.isNotEmpty) params['subject_name'] = subjectName;
    if (query != null && query.trim().isNotEmpty) params['q'] = query.trim();
    final res = await http
        .get(_uri('/curriculum/explore/topics', params), headers: _headers)
        .timeout(const Duration(seconds: 25));
    return _decodeList(res)
        .map((e) => OfficialProgression.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<Map<String, dynamic>> getBackgroundDigest() async {
    final res = await http
        .get(_uri('/curriculum/student/digest'), headers: _headers)
        .timeout(const Duration(seconds: 20));
    return _decodeMap(res);
  }

  // -------------------------------------------------------------------------
  // ADMIN (CONTAINER + MONGODB USERS)
  // -------------------------------------------------------------------------

  Future<AdminDashboardData> getAdminDashboard() async {
    final res = await http
        .get(_uri('/curriculum/admin/dashboard'), headers: _headers)
        .timeout(const Duration(seconds: 25));
    return AdminDashboardData.fromJson(_decodeMap(res));
  }

  Future<OfficialProgression> createOfficialProgression({
    required int subsystemId,
    required int classId,
    required String subjectName,
    required String topicTitle,
    String? subtopics,
    required int weekNumber,
    required String startDate,
    required String endDate,
    String? studyDays,
  }) async {
    final res = await http
        .post(
          _uri('/curriculum/admin/progressions'),
          headers: _headers,
          body: jsonEncode({
            'subsystem_id': subsystemId,
            'class_id': classId,
            'subject_name': subjectName,
            'topic_title': topicTitle,
            'subtopics': subtopics,
            'week_number': weekNumber,
            'start_date': startDate,
            'end_date': endDate,
            'study_days': studyDays,
          }),
        )
        .timeout(const Duration(seconds: 25));
    return OfficialProgression.fromJson(_decodeMap(res));
  }

  Future<OfficialProgression?> updateOfficialProgression({
    required int id,
    required int classId,
    String? subjectName,
    String? topicTitle,
    String? subtopics,
    int? weekNumber,
    String? startDate,
    String? endDate,
    String? studyDays,
  }) async {
    final res = await http
        .patch(
          _uri('/curriculum/admin/progressions/$id'),
          headers: _headers,
          body: jsonEncode({
            'class_id': classId,
            if (subjectName != null) 'subject_name': subjectName,
            if (topicTitle != null) 'topic_title': topicTitle,
            if (subtopics != null) 'subtopics': subtopics,
            if (weekNumber != null) 'week_number': weekNumber,
            if (startDate != null) 'start_date': startDate,
            if (endDate != null) 'end_date': endDate,
            if (studyDays != null) 'study_days': studyDays,
          }),
        )
        .timeout(const Duration(seconds: 25));
    return OfficialProgression.fromJson(_decodeMap(res));
  }

  Future<void> deleteOfficialProgression(int progressionId) async {
    final res = await http
        .delete(_uri('/curriculum/admin/progressions/$progressionId'), headers: _headers)
        .timeout(const Duration(seconds: 20));
    _decodeMap(res);
  }

  Future<void> deleteUploadedFolder(String folderName) async {
    final encoded = Uri.encodeComponent(folderName);
    final res = await http
        .delete(_uri('/curriculum/admin/folders/$encoded'), headers: _headers)
        .timeout(const Duration(seconds: 25));
    _decodeMap(res);
  }

  Future<Map<String, dynamic>> uploadCurriculumFiles({
    required List<({String name, List<int> bytes})> files,
  }) =>
      _uploadMultipartFiles('/curriculum/admin/upload-curriculum', files);

  Future<Map<String, dynamic>> uploadProgramsFiles({
    required List<({String name, List<int> bytes})> files,
  }) =>
      _uploadMultipartFiles('/curriculum/admin/upload-programs', files);

  Future<Map<String, dynamic>> uploadProgressionsFiles({
    required List<({String name, List<int> bytes})> files,
  }) =>
      _uploadMultipartFiles('/curriculum/admin/upload-progressions', files);

  Future<Map<String, dynamic>> _uploadMultipartFiles(
    String path,
    List<({String name, List<int> bytes})> files,
  ) async {
    final req = http.MultipartRequest('POST', _uri(path));
    if (token != null && token!.isNotEmpty) {
      req.headers['Authorization'] = 'Bearer $token';
    }
    for (final f in files) {
      req.files.add(http.MultipartFile.fromBytes('files', f.bytes, filename: f.name));
    }
    final streamed = await req.send().timeout(const Duration(seconds: 90));
    final res = await http.Response.fromStream(streamed);
    return _decodeMap(res);
  }

  Future<String> getProgramTemplate() async {
    final res = await http
        .get(_uri('/curriculum/admin/template/program'), headers: _headers)
        .timeout(const Duration(seconds: 15));
    if (res.statusCode >= 400) throw Exception(_extractError(res));
    return res.body;
  }

  Future<String> getProgressionTemplate() async {
    final res = await http
        .get(_uri('/curriculum/admin/template/progression'), headers: _headers)
        .timeout(const Duration(seconds: 15));
    if (res.statusCode >= 400) throw Exception(_extractError(res));
    return res.body;
  }

  Future<List<Map<String, dynamic>>> getAdminUsers() async {
    final res = await http
        .get(_uri('/curriculum/admin/users'), headers: _headers)
        .timeout(const Duration(seconds: 20));
    return _decodeList(res).map((e) => Map<String, dynamic>.from(e as Map)).toList();
  }

  Future<Map<String, dynamic>> createAdminUser({
    required String fullName,
    required String email,
    required String password,
    String role = 'student',
    int? subsystemId,
    int? classId,
  }) async {
    final res = await http
        .post(
          _uri('/curriculum/admin/users'),
          headers: _headers,
          body: jsonEncode({
            'full_name': fullName,
            'email': email,
            'password': password,
            'role': role,
            'subsystem_id': subsystemId,
            'class_id': classId,
          }),
        )
        .timeout(const Duration(seconds: 20));
    return _decodeMap(res);
  }

  Future<Map<String, dynamic>> updateUserStatus(int userId, bool isActive) async {
    final res = await http
        .patch(
          _uri('/curriculum/admin/users/$userId/status'),
          headers: _headers,
          body: jsonEncode({'is_active': isActive}),
        )
        .timeout(const Duration(seconds: 20));
    return _decodeMap(res);
  }

  Future<void> deleteAdminUser(int userId) async {
    final res = await http
        .delete(_uri('/curriculum/admin/users/$userId'), headers: _headers)
        .timeout(const Duration(seconds: 20));
    _decodeMap(res);
  }

  // -------------------------------------------------------------------------
  // AI TUTOR (MONGODB + SERVER-SIDE GEMINI)
  // -------------------------------------------------------------------------

  Future<AiResponse> askTutor({
    int? progressionId,
    String? subjectName,
    String? topicTitle,
    required String question,
    String tutorMode = 'guided',
    List<Map<String, String>>? conversationHistory,
  }) async {
    final res = await http
        .post(
          _uri('/ai/ask'),
          headers: _headers,
          body: jsonEncode({
            'progression_id': progressionId,
            'subject_name': subjectName,
            'topic_title': topicTitle,
            'question': question,
            'tutor_mode': tutorMode,
            'conversation_history': conversationHistory ?? [],
          }),
        )
        .timeout(const Duration(seconds: 60));
    return AiResponse.fromJson(_decodeMap(res));
  }

  Future<AiResponse> askTutorMultimodal({
    int? progressionId,
    String? subjectName,
    String? topicTitle,
    String question = '',
    String tutorMode = 'guided',
    required List<({String name, List<int> bytes})> mediaFiles,
    List<Map<String, String>>? conversationHistory,
  }) async {
    final req = http.MultipartRequest('POST', _uri('/ai/ask-multimodal'));
    if (token != null && token!.isNotEmpty) {
      req.headers['Authorization'] = 'Bearer $token';
    }
    req.headers['X-App-Language'] = languageCode;
    req.fields['question'] = question;
    req.fields['tutor_mode'] = tutorMode;
    if (progressionId != null) req.fields['progression_id'] = '$progressionId';
    if (subjectName != null) req.fields['subject_name'] = subjectName;
    if (topicTitle != null) req.fields['topic_title'] = topicTitle;
    for (final f in mediaFiles) {
      req.files.add(http.MultipartFile.fromBytes('files', f.bytes, filename: f.name));
    }
    final streamed = await req.send().timeout(const Duration(seconds: 75));
    final res = await http.Response.fromStream(streamed);
    return AiResponse.fromJson(_decodeMap(res));
  }

  Future<({String text, String modelUsed})> transcribeAudio({
    required String filename,
    required List<int> bytes,
    String language = 'en',
  }) async {
    final req = http.MultipartRequest('POST', _uri('/ai/transcribe'));
    if (token != null && token!.isNotEmpty) {
      req.headers['Authorization'] = 'Bearer $token';
    }
    req.fields['language'] = language;
    req.files.add(http.MultipartFile.fromBytes('audio', bytes, filename: filename));
    final streamed = await req.send().timeout(const Duration(seconds: 45));
    final res = await http.Response.fromStream(streamed);
    final map = _decodeMap(res);
    return (
      text: (map['text'] ?? '').toString(),
      modelUsed: (map['model_used'] ?? 'gemini').toString(),
    );
  }

  Future<AiResponse> summarizeTopic({
    int? progressionId,
    String? subjectName,
    String? topicTitle,
  }) async {
    final res = await http
        .post(
          _uri('/ai/summarize'),
          headers: _headers,
          body: jsonEncode({
            'progression_id': progressionId,
            'subject_name': subjectName,
            'topic_title': topicTitle,
          }),
        )
        .timeout(const Duration(seconds: 75));
    return AiResponse.fromJson(_decodeMap(res));
  }

  Future<AiResponse> generateQuiz({
    int? progressionId,
    String? subjectName,
    String? topicTitle,
    int numQuestions = 5,
    bool examMode = false,
  }) async {
    final res = await http
        .post(
          _uri('/ai/quiz'),
          headers: _headers,
          body: jsonEncode({
            'progression_id': progressionId,
            'subject_name': subjectName,
            'topic_title': topicTitle,
            'num_questions': numQuestions,
            'exam_mode': examMode,
          }),
        )
        .timeout(const Duration(seconds: 60));
    return AiResponse.fromJson(_decodeMap(res));
  }

  Future<AiResponse> gradeQuizSubmission({
    int? progressionId,
    String? subjectName,
    String? topicTitle,
    required List<QuizQuestion> quiz,
    required Map<String, dynamic> typedAnswers,
    String note = '',
    List<({String name, List<int> bytes})> paperImages = const [],
  }) async {
    final res = await http
        .post(
          _uri('/ai/grade-quiz'),
          headers: _headers,
          body: jsonEncode({
            'progression_id': progressionId,
            'subject_name': subjectName,
            'topic_title': topicTitle,
            'quiz': quiz.map((q) => q.toJson()).toList(),
            'typed_answers': typedAnswers,
            'note': note,
          }),
        )
        .timeout(const Duration(seconds: 45));
    return AiResponse.fromJson(_decodeMap(res));
  }

  Future<List<AiHistoryItem>> getAiHistory({int limit = 60}) async {
    final res = await http
        .get(_uri('/ai/history', {'limit': '$limit'}), headers: _headers)
        .timeout(const Duration(seconds: 20));
    return _decodeList(res)
        .map((e) => AiHistoryItem.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<bool> deleteAiHistoryItem(int id) async {
    try {
      final res = await http
          .delete(_uri('/ai/history/$id'), headers: _headers)
          .timeout(const Duration(seconds: 15));
      return res.statusCode < 400;
    } catch (_) {
      return false;
    }
  }

  Future<bool> clearAiHistory() async {
    try {
      final res = await http
          .delete(_uri('/ai/history'), headers: _headers)
          .timeout(const Duration(seconds: 15));
      return res.statusCode < 400;
    } catch (_) {
      return false;
    }
  }

  Future<String> translateText({
    required String text,
    required String targetLanguage,
  }) async {
    try {
      final res = await http
          .post(
            _uri('/ai/translate'),
            headers: _headers,
            body: jsonEncode({'text': text, 'target_language': targetLanguage}),
          )
          .timeout(const Duration(seconds: 45));
      return (_decodeMap(res)['translated_text'] ?? text).toString();
    } catch (_) {
      return text;
    }
  }

  Future<List<QuizQuestion>> translateQuiz({
    required List<QuizQuestion> quiz,
    required String targetLanguage,
  }) async {
    try {
      final res = await http
          .post(
            _uri('/ai/translate-quiz'),
            headers: _headers,
            body: jsonEncode({
              'quiz': quiz.map((q) => q.toJson()).toList(),
              'target_language': targetLanguage,
            }),
          )
          .timeout(const Duration(seconds: 45));
      return _decodeList(res)
          .map((e) => QuizQuestion.fromJson(e as Map<String, dynamic>))
          .toList();
    } catch (_) {
      return quiz;
    }
  }

  SimulationData buildSimulation(String topic, String subject, bool fr) {
    return SimulationData(
      title: fr ? 'Simulation visuelle : $topic' : 'Visual Walkthrough: $topic',
      hobbyConnection: '',
      learningStyleFocus: fr ? 'Apprentissage visuel' : 'Visual model',
      scenario: fr ? 'Exploration de $topic en $subject.' : 'Exploring $topic in $subject.',
      steps: [
        SimulationStep(
          stepNumber: 1,
          title: fr ? '1. Définition & Principes' : '1. Core Principles',
          action: fr ? 'Identifier les bases de $topic.' : 'Identify the core concepts of $topic.',
          outcome: fr ? 'Bases acquises.' : 'Foundation clear.',
        ),
        SimulationStep(
          stepNumber: 2,
          title: fr ? '2. Application Examen' : '2. Exam Application',
          action: fr ? 'Résoudre un cas pratique officiel.' : 'Apply to a Cameroon GCE-style question.',
          outcome: fr ? 'Maîtrise validée.' : 'Exam-ready.',
        ),
      ],
      keyTakeaway: fr ? 'Maîtrise progressive de $topic.' : 'Step-by-step mastery of $topic.',
    );
  }

  Map<String, dynamic> _decodeMap(http.Response res) {
    if (res.statusCode >= 400) {
      throw Exception(_extractError(res));
    }
    return jsonDecode(res.body) as Map<String, dynamic>;
  }

  List<dynamic> _decodeList(http.Response res) {
    if (res.statusCode >= 400) {
      throw Exception(_extractError(res));
    }
    return jsonDecode(res.body) as List<dynamic>;
  }

  String _extractError(http.Response res) {
    try {
      final decoded = jsonDecode(res.body);
      if (decoded is Map && decoded['detail'] != null) {
        return decoded['detail'].toString();
      }
    } catch (_) {}
    return 'HTTP ${res.statusCode}: ${res.reasonPhrase ?? 'Request failed'}';
  }
}
