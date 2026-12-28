// Pure Dart text, subject, topic, and math notation normalizers for Kivora.

String cleanSubjectName(String raw) {
  var s = raw.trim();
  if (s.isEmpty) return '';

  final prefixRe = RegExp(
    r'^(Classe de \d+ème|Première [A-Za-z]+|\d+ème année|[A-Z]{1,4})\s*-\s*',
    caseSensitive: false,
  );
  final m = prefixRe.firstMatch(s);
  if (m != null) {
    s = s.substring(m.end).trim();
  }

  if (s.contains(' - ')) {
    s = s.split(' - ')[0].trim();
  }

  s = s.replaceAll(RegExp(r'\(ID-\d+\)', caseSensitive: false), '').trim();
  if (s.toLowerCase().endsWith(' ok')) {
    s = s.substring(0, s.length - 3).trim();
  }

  final low = s.toLowerCase();
  if (low.startsWith('commerce stt')) {
    return 'Commerce';
  }
  if (low.contains('fran') || low == 'french') {
    return 'Français';
  }
  return s;
}

String localizeSubject(String raw, bool isFr) {
  var s = cleanSubjectName(raw);
  if (s.isEmpty) return '';
  final low = s.toLowerCase();

  if (isFr) {
    if (low.contains('manual labour') || low.contains('handicraft') || low.contains('manual labor')) {
      if (low.contains('animal')) return 'Travail manuel (Production Animale)';
      if (low.contains('crop') || low.contains('plant') || low.contains('veget')) {
        return 'Travail manuel (Production Végétale)';
      }
      return 'Travail manuel (Artisanat)';
    }
    if (low.contains('guidance') || low.contains('counselling')) return 'Orientation Conseil';
    if (low.contains('business management')) return "Gestion d'entreprise";
    if (low.contains('business math')) return 'Mathématiques de gestion';
    if (low.contains('applied steno') || low.contains('stenotypy')) return 'Sténotypie appliquée';
    if (low.contains('material management')) return 'Gestion des matières';
    if (low.contains('stock management')) return 'Gestion des stocks';
    if (low.contains('automated system')) return 'Systèmes automatisés';
    if (low.contains('accounting')) return 'Comptabilité';
    if (low.contains('commerce') || low.contains('finance')) return 'Commerce et Finance';
    if (low.contains('chemistry')) return 'Chimie';
    if (low.contains('biology')) return 'Biologie';
    if (low.contains('physics')) return 'Physique';
    if (low.contains('mathematics') || low.contains('maths')) return 'Mathématiques';
    if (low.contains('computer science') || low.contains('ict')) return 'Informatique';
    if (low.contains('history')) return 'Histoire';
    if (low.contains('geography')) return 'Géographie';
    if (low.contains('philosophy')) return 'Philosophie';
    if (low.contains('economics')) return 'Économie';
    if (low.contains('citizenship')) return 'Éducation à la citoyenneté';
    if (low.contains('fashion') || low.contains('clothing')) return 'Dessin de Mode';
    if (low.contains('science')) return 'Sciences';
    if (low.contains('french')) return 'Français';
    if (low.contains('english')) return 'Anglais';
    return s;
  } else {
    if (low.contains('travail manuel')) {
      if (low.contains('artisanat')) return 'Manual Labour (Handicraft)';
      if (low.contains('animal') || low.contains('animale')) return 'Manual Labour (Animal Husbandry)';
      if (low.contains('veget') || low.contains('végét')) return 'Manual Labour (Crop Production)';
      return 'Manual Labour (Handicraft)';
    }
    if (low.contains('orientation') || low.contains('conseil')) return 'Guidance & Counselling';
    if (low.contains("gestion d'entreprise") || low.contains('organisation')) return 'Business Management';
    if (low.contains('gestion des mat') || low.contains('matieres') || low.contains('matières')) {
      return 'Material Management';
    }
    if (low.contains('gestion des stocks')) return 'Stock Management';
    if (low.contains('sténotypie') || low.contains('stenotypie')) return 'Applied Stenotypy';
    if (low.contains('systèmes automatisés') || low.contains('systemes automatises')) {
      return 'Automated Systems';
    }
    if (low.contains('comptabilit')) return 'Accounting';
    if (low.contains('commerce')) return 'Commerce & Finance';
    if (low.contains('chimie')) return 'Chemistry';
    if (low.contains('biologie') || low.contains('svteehb') || low.contains('svt')) return 'Biology';
    if (low.contains('physique')) return 'Physics';
    if (low.contains('mathématique') || low.contains('mathematique')) return 'Mathematics';
    if (low.contains('informatique')) return 'Computer Science';
    if (low.contains('histoire')) return 'History';
    if (low.contains('géographie') || low.contains('geographie')) return 'Geography';
    if (low.contains('philosophie')) return 'Philosophy';
    if (low.contains('économie') || low.contains('economie')) return 'Economics';
    if (low.contains('citoyenneté') || low.contains('citoyennete')) return 'Citizenship Education';
    if (low.contains('dessin de mode')) return 'Fashion Drawing';
    if (low.contains('sciences') || low.contains('science')) return 'Sciences';
    if (low.contains('français') || low.contains('francais')) return 'French';
    if (low.contains('anglais')) return 'English';
    return s;
  }
}

String localizeTopicTitle(String raw, bool isFr) {
  var s = raw.trim();
  if (s.isEmpty) return s;

  if (isFr) {
    s = s.replaceAll(RegExp(r'^Lesson\s+', caseSensitive: false), 'Leçon ');
    s = s.replaceAll(RegExp(r'^Chapter\s+', caseSensitive: false), 'Chapitre ');
    s = s.replaceAll(RegExp(r'^Unit\s+', caseSensitive: false), 'Unité ');
    s = s.replaceAll(RegExp(r'\bSession\s+(\d+)', caseSensitive: false), r'Séance $1');
    s = s.replaceAll(RegExp(r'\bIntroduction to\b', caseSensitive: false), 'Introduction à');
    s = s.replaceAll(RegExp(r'\bRadioactivity\b', caseSensitive: false), 'La radioactivité');
    s = s.replaceAll(RegExp(r'\bFactor Theorem\b', caseSensitive: false), 'Théorème du facteur');
    s = s.replaceAll(RegExp(r'\bPolynomials\b', caseSensitive: false), 'Polynômes');
  } else {
    s = s.replaceAll(RegExp(r'^Leçon\s+', caseSensitive: false), 'Lesson ');
    s = s.replaceAll(RegExp(r'^Chapitre\s+', caseSensitive: false), 'Chapter ');
    s = s.replaceAll(RegExp(r'^Unité\s+', caseSensitive: false), 'Unit ');
    s = s.replaceAll(RegExp(r'\bSéance\s+(\d+)', caseSensitive: false), r'Session $1');
    s = s.replaceAll(RegExp(r'\bLa radioactivité\b', caseSensitive: false), 'Radioactivity');
    s = s.replaceAll(RegExp(r'\bThéorème du facteur\b', caseSensitive: false), 'Factor Theorem');
    s = s.replaceAll(RegExp(r'\bPolynômes\b', caseSensitive: false), 'Polynomials');
  }
  return s;
}

String cleanMathNotation(String raw, [String? studentName, bool isFr = false]) {
  var s = raw;
  final name = (studentName ?? '').trim();
  if (name.isNotEmpty && name.toLowerCase() != 'student') {
    final firstName = name.split(RegExp(r'\s+')).first;
    final capName = firstName[0].toUpperCase() + firstName.substring(1);
    final target = isFr ? 'Bonjour $capName !' : 'Good morning, $capName!';
    s = s.replaceAll(
      RegExp(r'\b(Good morning|Welcome|Hello),?\s+(?:class|everyone|students)\s*!?', caseSensitive: false),
      target,
    );
    s = s.replaceAll(
      RegExp(r'\b(Bonjour|Bienvenue)\s+(?:la classe|à tous|chers élèves)\s*!?', caseSensitive: false),
      target,
    );
  }

  s = s.replaceAllMapped(
    RegExp(r'\\(?:text|mathrm|mathbf|mathit)\{([^{}]+)\}'),
    (m) => m.group(1) ?? '',
  );
  s = s.replaceAllMapped(
    RegExp(r'\\frac\{([^{}]+)\}\{([^{}]+)\}'),
    (m) => '(${m.group(1)} / ${m.group(2)})',
  );
  s = s.replaceAllMapped(
    RegExp(r'\\sqrt\{([^{}]+)\}'),
    (m) => '√(${m.group(1)})',
  );
  const replacements = {
    r'\implies': '⇒', r'\impliedby': '⇐', r'\iff': '⇔',
    r'\times': '×', r'\cdot': '·', r'\div': '÷', r'\pm': '±',
    r'\leq': '≤', r'\le': '≤', r'\geq': '≥', r'\ge': '≥',
    r'\neq': '≠', r'\ne': '≠', r'\approx': '≈', r'\infty': '∞',
    r'\pi': 'π', r'\theta': 'θ', r'\alpha': 'α', r'\beta': 'β',
    r'\Delta': 'Δ', r'\rightarrow': '→', r'\to': '→', r'\leftarrow': '←',
  };
  replacements.forEach((k, v) => s = s.replaceAll(k, v));
  s = s.replaceAll(r'$$', '');
  s = s.replaceAllMapped(RegExp(r'\$([^$\n]{1,160})\$'), (m) => m.group(1) ?? '');
  s = s.replaceAll('[ ] ', '☐ ').replaceAll('[x] ', '☑ ').replaceAll('[X] ', '☑ ');
  return s;
}

int daySlotForProgression(String studyDays, String subjectName) {
  final d = studyDays.toLowerCase().trim();
  if (d.contains('lundi') || d.contains('monday')) return 0;
  if (d.contains('mardi') || d.contains('tuesday')) return 1;
  if (d.contains('mercredi') || d.contains('wednesday')) return 2;
  if (d.contains('jeudi') || d.contains('thursday')) return 3;
  if (d.contains('vendredi') || d.contains('friday')) return 4;
  if (d.contains('samedi') || d.contains('saturday') || d.contains('dimanche') || d.contains('sunday')) return 5;
  return (subjectName.hashCode.abs()) % 5;
}
