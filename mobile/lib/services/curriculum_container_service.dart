import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'supabase_cloud_service.dart';

/// Curriculum Container Service (Object Storage — NOT Database Tables).
///
/// Stores ALL Admin-uploaded programs & topics in the `curriculum-container`
/// storage bucket:
///   - `manifest.json`                  : folder registry, counts, next_id
///   - `classes/class_<classId>.json`   : fast per-class topic bundle
///   - `folders/<slug>_meta.json`       : folder summary metadata
///
/// Guarantees:
///   - ADD    : uploads/adds directly into the Container (never DB tables).
///   - CHANGE : edits a topic or replaces a folder so ONLY the changed content exists.
///   - REMOVE : totally deletes the folder/topic from every affected class bundle & manifest.
///   - READ   : students load ALL topics for their class directly from `classes/class_<id>.json`
///              and filter cleanly by the subjects they offer.
class CurriculumContainerService {
  static const String bucket = 'curriculum-container';
  static const String _baseUrl = SupabaseCloudService.supabaseUrl;
  static const String _anonKey = SupabaseCloudService.supabaseAnonKey;

  static final Map<int, List<Map<String, dynamic>>> _classMemCache = {};
  static Map<String, dynamic>? _manifestMemCache;

  static Map<String, String> get _headers => {
        'apikey': _anonKey,
        'Authorization': 'Bearer $_anonKey',
      };

  static String slugify(String name) {
    final s = name
        .trim()
        .toLowerCase()
        .replaceAll(RegExp(r'[^a-z0-9]+'), '_')
        .replaceAll(RegExp(r'^_+|_+$'), '');
    return s.isEmpty ? 'curriculum' : s;
  }

  static Uri _readUri(String relPath) {
    final ts = DateTime.now().millisecondsSinceEpoch;
    return Uri.parse('$_baseUrl/storage/v1/object/public/$bucket/$relPath?t=$ts');
  }

  static Uri _writeUri(String relPath) =>
      Uri.parse('$_baseUrl/storage/v1/object/$bucket/$relPath');

  static Uri _deleteUri() =>
      Uri.parse('$_baseUrl/storage/v1/object/$bucket');

  static Future<void> _putJson(String relPath, Object data) async {
    final bytes = utf8.encode(jsonEncode(data));
    final res = await http
        .post(
          _writeUri(relPath),
          headers: {
            ..._headers,
            'Content-Type': 'application/json',
            'x-upsert': 'true',
          },
          body: bytes,
        )
        .timeout(const Duration(seconds: 45));
    if (res.statusCode >= 300) {
      throw Exception('Container write failed ($relPath): ${res.statusCode} ${res.body}');
    }
  }

  static Future<void> _deleteObjects(List<String> paths) async {
    if (paths.isEmpty) return;
    try {
      final req = http.Request('DELETE', _deleteUri());
      req.headers.addAll({
        ..._headers,
        'Content-Type': 'application/json',
      });
      req.body = jsonEncode({'prefixes': paths});
      final streamed = await req.send().timeout(const Duration(seconds: 20));
      await http.Response.fromStream(streamed);
    } catch (_) {}
  }

  static void clearMemoryCache() {
    _manifestMemCache = null;
    _classMemCache.clear();
  }

  // =========================================================================
  // READS (Manifest, Per-Class Topics, Distinct Subjects, Lookup by ID)
  // =========================================================================

  static Future<Map<String, dynamic>> loadManifest({
    bool forceRefresh = false,
  }) async {
    if (!forceRefresh && _manifestMemCache != null) {
      return Map<String, dynamic>.from(_manifestMemCache!);
    }
    try {
      final res = await http
          .get(_readUri('manifest.json'), headers: _headers)
          .timeout(const Duration(seconds: 15));
      if (res.statusCode == 200) {
        final decoded = jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
        _manifestMemCache = decoded;
        try {
          final prefs = await SharedPreferences.getInstance();
          await prefs.setString('kivora_container_manifest', jsonEncode(decoded));
        } catch (_) {}
        return Map<String, dynamic>.from(decoded);
      }
    } catch (_) {}

    // Offline fallback
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString('kivora_container_manifest');
      if (raw != null && raw.isNotEmpty) {
        final decoded = jsonDecode(raw) as Map<String, dynamic>;
        _manifestMemCache = decoded;
        return Map<String, dynamic>.from(decoded);
      }
    } catch (_) {}

    return {
      'version': 1,
      'updated_at': DateTime.now().toUtc().toIso8601String(),
      'next_id': 1,
      'total_topics': 0,
      'class_counts': <String, dynamic>{},
      'folders': <dynamic>[],
    };
  }

  static Future<List<Map<String, dynamic>>> loadClassTopics(
    int classId, {
    bool forceRefresh = false,
  }) async {
    if (!forceRefresh && _classMemCache.containsKey(classId)) {
      return List<Map<String, dynamic>>.from(_classMemCache[classId]!);
    }
    // Check fast local SharedPreferences cache first when not forcing a write-refresh
    final cacheKey = 'kivora_container_class_$classId';
    if (!forceRefresh) {
      try {
        final prefs = await SharedPreferences.getInstance();
        final cachedRaw = prefs.getString(cacheKey);
        if (cachedRaw != null && cachedRaw.isNotEmpty) {
          final decoded = jsonDecode(cachedRaw) as List<dynamic>;
          final list = decoded
              .map((e) => Map<String, dynamic>.from(e as Map))
              .toList();
          _classMemCache[classId] = list;
          // Refresh silently in background so admin updates arrive without slowing UI
          Future(() => _fetchAndCacheClassTopics(classId, cacheKey));
          return List<Map<String, dynamic>>.from(list);
        }
      } catch (_) {}
    }
    return _fetchAndCacheClassTopics(classId, cacheKey);
  }

  static Future<List<Map<String, dynamic>>> _fetchAndCacheClassTopics(
    int classId,
    String cacheKey,
  ) async {
    try {
      final res = await http
          .get(_readUri('classes/class_$classId.json'), headers: _headers)
          .timeout(const Duration(seconds: 15));
      if (res.statusCode == 200) {
        final decoded =
            jsonDecode(utf8.decode(res.bodyBytes)) as Map<String, dynamic>;
        final rawTopics = (decoded['topics'] as List<dynamic>? ?? [])
            .map((e) => Map<String, dynamic>.from(e as Map))
            .toList();
        _classMemCache[classId] = rawTopics;
        try {
          final prefs = await SharedPreferences.getInstance();
          await prefs.setString(cacheKey, jsonEncode(rawTopics));
        } catch (_) {}
        return List<Map<String, dynamic>>.from(rawTopics);
      }
      if (res.statusCode == 400 || res.statusCode == 404) {
        _classMemCache[classId] = [];
        return [];
      }
    } catch (_) {}
    return List<Map<String, dynamic>>.from(_classMemCache[classId] ?? const []);
  }

  static Future<List<String>> getClassSubjects(
    int classId, {
    bool forceRefresh = false,
  }) async {
    final topics = await loadClassTopics(classId, forceRefresh: forceRefresh);
    final set = <String>{};
    for (final t in topics) {
      final cleaned = cleanSubjectName((t['subject_name'] ?? '').toString());
      if (cleaned.length > 1) set.add(cleaned);
    }
    return set.toList()..sort();
  }

  static Future<Map<String, dynamic>?> getTopicById(
    int topicId, {
    int? classIdHint,
  }) async {
    if (classIdHint != null) {
      final list = await loadClassTopics(classIdHint);
      for (final t in list) {
        if ((t['id'] as num?)?.toInt() == topicId) return t;
      }
    }
    // Check already cached classes first
    for (final list in _classMemCache.values) {
      for (final t in list) {
        if ((t['id'] as num?)?.toInt() == topicId) return t;
      }
    }
    // Fallback: inspect manifest classes
    final manifest = await loadManifest();
    final counts = (manifest['class_counts'] as Map?) ?? {};
    for (final k in counts.keys) {
      final cid = int.tryParse('$k');
      if (cid == null || cid == classIdHint) continue;
      final list = await loadClassTopics(cid);
      for (final t in list) {
        if ((t['id'] as num?)?.toInt() == topicId) return t;
      }
    }
    return null;
  }

  static Future<List<Map<String, dynamic>>> loadRecentSampleTopics({
    int limit = 40,
  }) async {
    final manifest = await loadManifest(forceRefresh: true);
    final counts = (manifest['class_counts'] as Map?) ?? {};
    final out = <Map<String, dynamic>>[];
    for (final k in counts.keys) {
      final cid = int.tryParse('$k');
      if (cid == null) continue;
      final list = await loadClassTopics(cid);
      for (final item in list.reversed) {
        out.add(item);
        if (out.length >= limit) return out;
      }
    }
    return out;
  }

  // =========================================================================
  // ADMIN WRITE LIFECYCLE: ADD / CHANGE (REPLACE OR EDIT) / REMOVE
  // =========================================================================

  /// Upload/add a folder of parsed topics into the Container (NEVER into DB tables).
  /// If a folder with the same name already exists, its previous entries are replaced
  /// so ONLY the new/changed content remains.
  static Future<Map<String, dynamic>> upsertFolderTopics({
    required String folderName,
    required int filesCount,
    required List<Map<String, dynamic>> items,
    required Map<int, String> subsystemNames,
    required Map<int, String> classNames,
  }) async {
    final manifest = await loadManifest(forceRefresh: true);
    final slug = slugify(folderName);
    var nextId = (manifest['next_id'] as num?)?.toInt() ?? 1;
    final classCounts = Map<String, dynamic>.from(
      (manifest['class_counts'] as Map?) ?? {},
    );
    final existingFolders = ((manifest['folders'] as List?) ?? [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();

    final prevFolder = existingFolders.where((f) {
      return f['slug'] == slug ||
          (f['folder_name'] ?? '').toString().trim().toLowerCase() ==
              folderName.trim().toLowerCase();
    }).toList();

    final affectedClasses = <int>{};
    for (final pf in prevFolder) {
      for (final c in (pf['class_ids'] as List? ?? [])) {
        final cid = (c as num?)?.toInt();
        if (cid != null) affectedClasses.add(cid);
      }
    }

    final groupedNew = <int, List<Map<String, dynamic>>>{};
    for (final raw in items) {
      final sid = (raw['subsystem_id'] as num).toInt();
      final cid = (raw['class_id'] as num).toInt();
      affectedClasses.add(cid);
      final tid = nextId++;
      groupedNew.putIfAbsent(cid, () => []).add({
        'id': tid,
        'folder_slug': slug,
        'folder_name': folderName,
        'subsystem_id': sid,
        'subsystem_name': subsystemNames[sid] ?? '',
        'class_id': cid,
        'class_name': classNames[cid] ?? '',
        'subject_name': (raw['subject_name'] ?? '').toString().trim(),
        'topic_title': (raw['topic_title'] ?? '').toString().trim(),
        'subtopics': (raw['subtopics'] ?? '').toString(),
        'week_number': (raw['week_number'] as num?)?.toInt() ?? 1,
        'start_date': (raw['start_date'] ?? '').toString(),
        'end_date': (raw['end_date'] ?? '').toString(),
        'study_days': (raw['study_days'] ?? '').toString(),
      });
    }

    final nowIso = DateTime.now().toUtc().toIso8601String();
    final emptyClassFilesToDelete = <String>[];

    for (final cid in affectedClasses) {
      final existing = await loadClassTopics(cid, forceRefresh: true);
      final kept = existing.where((t) {
        return t['folder_slug'] != slug &&
            (t['folder_name'] ?? '').toString().trim().toLowerCase() !=
                folderName.trim().toLowerCase();
      }).toList();
      final merged = <Map<String, dynamic>>[
        ...kept,
        ...(groupedNew[cid] ?? const <Map<String, dynamic>>[]),
      ];
      if (merged.isEmpty) {
        emptyClassFilesToDelete.add('classes/class_$cid.json');
        classCounts.remove('$cid');
        _classMemCache[cid] = [];
      } else {
        await _putJson('classes/class_$cid.json', {
          'class_id': cid,
          'class_name': classNames[cid] ?? '',
          'updated_at': nowIso,
          'topics': merged,
        });
        classCounts['$cid'] = merged.length;
        _classMemCache[cid] = merged;
      }
    }

    if (emptyClassFilesToDelete.isNotEmpty) {
      await _deleteObjects(emptyClassFilesToDelete);
    }

    final newClassIds = groupedNew.keys.toList()..sort();
    existingFolders.removeWhere((f) =>
        f['slug'] == slug ||
        (f['folder_name'] ?? '').toString().trim().toLowerCase() ==
            folderName.trim().toLowerCase());

    existingFolders.insert(0, {
      'folder_name': folderName,
      'slug': slug,
      'files_count': filesCount,
      'topics_added': items.length,
      'class_ids': newClassIds,
      'last_uploaded_at': nowIso,
    });

    await _putJson('folders/${slug}_meta.json', {
      'folder_name': folderName,
      'slug': slug,
      'files_count': filesCount,
      'topics_count': items.length,
      'class_ids': newClassIds,
      'updated_at': nowIso,
    });

    var totalTopics = 0;
    for (final v in classCounts.values) {
      totalTopics += (v as num?)?.toInt() ?? 0;
    }

    final updatedManifest = {
      'version': 1,
      'updated_at': nowIso,
      'next_id': nextId,
      'total_topics': totalTopics,
      'class_counts': classCounts,
      'folders': existingFolders,
    };
    await _putJson('manifest.json', updatedManifest);
    _manifestMemCache = updatedManifest;

    return {
      'folder_name': folderName,
      'topics_added': items.length,
      'total_topics': totalTopics,
    };
  }

  /// Add a single manual topic directly into the Container (under `Manual Entries`).
  static Future<Map<String, dynamic>> addSingleTopic({
    required int subsystemId,
    required String subsystemName,
    required int classId,
    required String className,
    required String subjectName,
    required String topicTitle,
    String? subtopics,
    required int weekNumber,
    required String startDate,
    required String endDate,
    String? studyDays,
  }) async {
    final manifest = await loadManifest(forceRefresh: true);
    var nextId = (manifest['next_id'] as num?)?.toInt() ?? 1;
    final tid = nextId++;
    final nowIso = DateTime.now().toUtc().toIso8601String();
    const folderName = 'Manual Entries';
    const slug = 'manual_entries';

    final entry = <String, dynamic>{
      'id': tid,
      'folder_slug': slug,
      'folder_name': folderName,
      'subsystem_id': subsystemId,
      'subsystem_name': subsystemName,
      'class_id': classId,
      'class_name': className,
      'subject_name': subjectName.trim(),
      'topic_title': topicTitle.trim(),
      'subtopics': (subtopics ?? '').trim(),
      'week_number': weekNumber,
      'start_date': startDate,
      'end_date': endDate,
      'study_days': (studyDays ?? '').trim(),
    };

    final existing = await loadClassTopics(classId, forceRefresh: true);
    final merged = [...existing, entry];
    await _putJson('classes/class_$classId.json', {
      'class_id': classId,
      'class_name': className,
      'updated_at': nowIso,
      'topics': merged,
    });
    _classMemCache[classId] = merged;

    final classCounts = Map<String, dynamic>.from(
      (manifest['class_counts'] as Map?) ?? {},
    );
    classCounts['$classId'] = merged.length;

    final folders = ((manifest['folders'] as List?) ?? [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();
    final idx = folders.indexWhere((f) => f['slug'] == slug);
    if (idx >= 0) {
      final f = folders[idx];
      final cids = ((f['class_ids'] as List?) ?? [])
          .map((e) => (e as num).toInt())
          .toSet()
        ..add(classId);
      f['topics_added'] = ((f['topics_added'] as num?)?.toInt() ?? 0) + 1;
      f['class_ids'] = cids.toList()..sort();
      f['last_uploaded_at'] = nowIso;
    } else {
      folders.insert(0, {
        'folder_name': folderName,
        'slug': slug,
        'files_count': 1,
        'topics_added': 1,
        'class_ids': [classId],
        'last_uploaded_at': nowIso,
      });
    }

    var totalTopics = 0;
    for (final v in classCounts.values) {
      totalTopics += (v as num?)?.toInt() ?? 0;
    }
    final updatedManifest = {
      'version': 1,
      'updated_at': nowIso,
      'next_id': nextId,
      'total_topics': totalTopics,
      'class_counts': classCounts,
      'folders': folders,
    };
    await _putJson('manifest.json', updatedManifest);
    _manifestMemCache = updatedManifest;
    return entry;
  }

  /// Change/edit an existing topic inside the Container so ONLY the updated content is stored.
  static Future<Map<String, dynamic>?> updateTopic({
    required int topicId,
    required int classId,
    String? subjectName,
    String? topicTitle,
    String? subtopics,
    int? weekNumber,
    String? startDate,
    String? endDate,
    String? studyDays,
  }) async {
    final existing = await loadClassTopics(classId, forceRefresh: true);
    final idx = existing.indexWhere((t) => (t['id'] as num?)?.toInt() == topicId);
    if (idx < 0) return null;

    final updated = Map<String, dynamic>.from(existing[idx]);
    if (subjectName != null) updated['subject_name'] = subjectName.trim();
    if (topicTitle != null) updated['topic_title'] = topicTitle.trim();
    if (subtopics != null) updated['subtopics'] = subtopics.trim();
    if (weekNumber != null) updated['week_number'] = weekNumber;
    if (startDate != null) updated['start_date'] = startDate;
    if (endDate != null) updated['end_date'] = endDate;
    if (studyDays != null) updated['study_days'] = studyDays.trim();

    existing[idx] = updated;
    final nowIso = DateTime.now().toUtc().toIso8601String();
    await _putJson('classes/class_$classId.json', {
      'class_id': classId,
      'class_name': updated['class_name'] ?? '',
      'updated_at': nowIso,
      'topics': existing,
    });
    _classMemCache[classId] = existing;
    return updated;
  }

  /// Totally remove a single topic from the Container.
  static Future<void> deleteTopic(int topicId, {int? classIdHint}) async {
    final manifest = await loadManifest(forceRefresh: true);
    final classCounts = Map<String, dynamic>.from(
      (manifest['class_counts'] as Map?) ?? {},
    );
    final classIds = <int>[
      if (classIdHint != null) classIdHint,
      ...classCounts.keys.map((k) => int.tryParse('$k')).whereType<int>(),
    ].toSet();

    final nowIso = DateTime.now().toUtc().toIso8601String();
    for (final cid in classIds) {
      final list = await loadClassTopics(cid, forceRefresh: true);
      final filtered =
          list.where((t) => (t['id'] as num?)?.toInt() != topicId).toList();
      if (filtered.length != list.length) {
        if (filtered.isEmpty) {
          await _deleteObjects(['classes/class_$cid.json']);
          classCounts.remove('$cid');
          _classMemCache[cid] = [];
        } else {
          await _putJson('classes/class_$cid.json', {
            'class_id': cid,
            'class_name': filtered.first['class_name'] ?? '',
            'updated_at': nowIso,
            'topics': filtered,
          });
          classCounts['$cid'] = filtered.length;
          _classMemCache[cid] = filtered;
        }
        var total = 0;
        for (final v in classCounts.values) {
          total += (v as num?)?.toInt() ?? 0;
        }
        final updatedManifest = {
          ...manifest,
          'updated_at': nowIso,
          'total_topics': total,
          'class_counts': classCounts,
        };
        await _putJson('manifest.json', updatedManifest);
        _manifestMemCache = updatedManifest;
        return;
      }
    }
  }

  /// Totally remove an uploaded folder and ALL of its topics from EVERY class bundle in the Container.
  static Future<int> deleteFolder(String folderName) async {
    final manifest = await loadManifest(forceRefresh: true);
    final slug = slugify(folderName);
    final classCounts = Map<String, dynamic>.from(
      (manifest['class_counts'] as Map?) ?? {},
    );
    final folders = ((manifest['folders'] as List?) ?? [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();

    final targetFolders = folders.where((f) {
      return f['slug'] == slug ||
          (f['folder_name'] ?? '').toString().trim().toLowerCase() ==
              folderName.trim().toLowerCase();
    }).toList();

    final classIdsToScan = <int>{};
    for (final tf in targetFolders) {
      for (final c in (tf['class_ids'] as List? ?? [])) {
        final cid = (c as num?)?.toInt();
        if (cid != null) classIdsToScan.add(cid);
      }
    }
    if (classIdsToScan.isEmpty) {
      for (final k in classCounts.keys) {
        final cid = int.tryParse('$k');
        if (cid != null) classIdsToScan.add(cid);
      }
    }

    var removedCount = 0;
    final nowIso = DateTime.now().toUtc().toIso8601String();
    final filesToDelete = <String>['folders/${slug}_meta.json'];

    for (final cid in classIdsToScan) {
      final list = await loadClassTopics(cid, forceRefresh: true);
      final kept = list.where((t) {
        return t['folder_slug'] != slug &&
            (t['folder_name'] ?? '').toString().trim().toLowerCase() !=
                folderName.trim().toLowerCase();
      }).toList();
      final diff = list.length - kept.length;
      if (diff > 0) {
        removedCount += diff;
        if (kept.isEmpty) {
          filesToDelete.add('classes/class_$cid.json');
          classCounts.remove('$cid');
          _classMemCache[cid] = [];
        } else {
          await _putJson('classes/class_$cid.json', {
            'class_id': cid,
            'class_name': kept.first['class_name'] ?? '',
            'updated_at': nowIso,
            'topics': kept,
          });
          classCounts['$cid'] = kept.length;
          _classMemCache[cid] = kept;
        }
      }
    }

    await _deleteObjects(filesToDelete);

    folders.removeWhere((f) =>
        f['slug'] == slug ||
        (f['folder_name'] ?? '').toString().trim().toLowerCase() ==
            folderName.trim().toLowerCase());

    var totalTopics = 0;
    for (final v in classCounts.values) {
      totalTopics += (v as num?)?.toInt() ?? 0;
    }

    final updatedManifest = {
      ...manifest,
      'updated_at': nowIso,
      'total_topics': totalTopics,
      'class_counts': classCounts,
      'folders': folders,
    };
    await _putJson('manifest.json', updatedManifest);
    _manifestMemCache = updatedManifest;
    return removedCount;
  }
}
