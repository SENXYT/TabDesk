// Android meldet als Sprache immer „C.UTF-8“, deshalb hielt Wine jedes Gerät für englisch.
// Mit LD_PRELOAD geladen, nennt diese Bibliothek Wine die Sprache Deutsch. Braucht keine C-Bibliothek. Bauen: siehe bauen.sh
__attribute__((visibility("default"))) char *setlocale(int category, const char *locale) {
    static char german[] = "de_DE.UTF-8";
    static char numbers[] = "C";  // Punkt statt Komma, sonst liest Wine eigene Zahlen falsch
    (void)locale;
    return category == 1 || category == 4 ? numbers : german;
}
