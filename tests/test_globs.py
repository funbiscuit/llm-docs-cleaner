from doc_llm_cleaner.globs import compile_glob, dir_can_be_pruned, match_glob


def test_double_star_matches_zero_or_more_dirs():
    assert match_glob("docs/a.md", "docs/**/*.md")
    assert match_glob("docs/x/y/a.md", "docs/**/*.md")
    assert not match_glob("docs/a.txt", "docs/**/*.md")
    assert not match_glob("docsx/a.md", "docs/**/*.md")


def test_leading_double_star():
    assert match_glob("A.java", "**/*.java")
    assert match_glob("src/main/A.java", "**/*.java")
    assert not match_glob("src/main/A.kt", "**/*.java")


def test_single_star_does_not_cross_slash():
    assert match_glob("a/b.txt", "a/*.txt")
    assert not match_glob("a/b/c.txt", "a/*.txt")
    assert not match_glob("a/b/c.txt", "a/*.txt")


def test_question_and_class():
    assert match_glob("file1.md", "file?.md")
    assert not match_glob("file10.md", "file?.md")
    assert match_glob("filea.md", "file[ab].md")
    assert not match_glob("filec.md", "file[ab].md")
    assert match_glob("filec.md", "file[!ab].md")


def test_hidden_dir_patterns():
    assert match_glob(".git/config", "**/.git/**")
    assert match_glob("sub/.git/config", "**/.git/**")
    assert not match_glob("sub/xgit/config", "**/.git/**")
    assert match_glob("a/b.txt", "a/**")
    assert compile_glob("a/**").match("a/b/c")


def test_dir_can_be_pruned():
    pats = ("**/.git/**", "**/generated/**")
    assert dir_can_be_pruned(".git", pats)
    assert dir_can_be_pruned("a/b/.git", pats)
    assert dir_can_be_pruned("src/generated", pats)
    assert not dir_can_be_pruned("src", pats)
    assert not dir_can_be_pruned("src/generatedx", pats)
