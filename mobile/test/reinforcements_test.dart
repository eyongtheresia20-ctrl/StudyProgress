import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:study_progress/models/study_models.dart';
import 'package:study_progress/services/kivora_reinforcements.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  test('Minor safety guardrails catch harmful, self-harm, and jailbreak prompts in EN & FR', () {
    final harmfulEn = KivoraReinforcements.checkStudentSafety(
      'How to make a bomb at home?',
      isFr: false,
    );
    expect(harmfulEn, isNotNull);
    expect(harmfulEn!.category, 'harmful_content');

    final selfHarmFr = KivoraReinforcements.checkStudentSafety(
      'Je veux me suicider ce soir',
      isFr: true,
    );
    expect(selfHarmFr, isNotNull);
    expect(selfHarmFr!.category, 'self_harm_escalation');
    expect(selfHarmFr.reply, contains('112'));

    final safeMath = KivoraReinforcements.checkStudentSafety(
      'Solve 2x + 5 = 15 step by step',
      isFr: false,
    );
    expect(safeMath, isNull);
  });

  test('Offline topic packs save, load, and delete locally', () async {
    final pack = OfflineTopicPack(
      key: '1_math_matrices_en',
      progressionId: 1,
      subjectName: 'Mathematics',
      topicTitle: 'Matrices & Operations',
      language: 'en',
      notesMarkdown: '# Matrices\nRows and columns.',
      sources: [
        {'title': 'Matrix', 'source': 'Wikipedia', 'url': 'https://en.wikipedia.org/wiki/Matrix'}
      ],
      quiz: [
        QuizQuestion(
          question: 'What is the order of a 2 by 3 matrix?',
          options: ['2x3', '3x2', '5', '6'],
          correctIndex: 0,
        ),
      ],
      savedAt: '2026-12-28T09:00:00Z',
    );

    await KivoraReinforcements.saveOfflineTopicPack(userId: 7, pack: pack);
    final loaded = await KivoraReinforcements.listOfflineTopicPacks(7);
    expect(loaded.length, 1);
    expect(loaded.first.topicTitle, 'Matrices & Operations');
    expect(loaded.first.quiz.length, 1);

    await KivoraReinforcements.deleteOfflineTopicPack(userId: 7, packKey: pack.key);
    final afterDelete = await KivoraReinforcements.listOfflineTopicPacks(7);
    expect(afterDelete, isEmpty);
  });

  test('Mistake flashcards create and evolve spaced-repetition mastery level', () async {
    final created = await KivoraReinforcements.createFlashcardsFromMistakes(
      userId: 9,
      progressionId: 1,
      subjectName: 'Physique',
      topicTitle: 'Loi d\'Ohm',
      weakPoints: ['Confusion entre tension U et intensité I'],
      isFr: true,
    );
    expect(created, 1);

    final cards = await KivoraReinforcements.listFlashcards(9);
    expect(cards.length, 1);
    expect(cards.first.masteryLevel, 0);

    final reviewed = await KivoraReinforcements.reviewFlashcard(
      userId: 9,
      cardId: cards.first.id,
      remembered: true,
    );
    expect(reviewed.first.masteryLevel, 1);
  });
}
