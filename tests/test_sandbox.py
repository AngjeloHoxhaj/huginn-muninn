import pytest

from huginn.sandbox import Forbidden, NotFound, Sandbox, SandboxError, validate_name


@pytest.fixture
def sb(tmp_path):
    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    (root / "a" / "f.txt").write_text("x")
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "link").symlink_to(outside)
    (root / "filelink").symlink_to(outside / "nope")
    return Sandbox({"R": root})


def test_resolves_inside(sb):
    assert sb.resolve("R/a/f.txt").name == "f.txt"
    assert sb.resolve("R").name == "root"
    assert sb.resolve("/R//a/./f.txt").name == "f.txt"


@pytest.mark.parametrize("bad", ["R/../outside", "R/a/../../outside", "../x", "R/.."])
def test_parent_refs_rejected(sb, bad):
    with pytest.raises(Forbidden):
        sb.resolve(bad)


def test_absolute_path_is_not_a_root(sb):
    with pytest.raises(NotFound):
        sb.resolve("/etc/passwd")


def test_symlink_escape_rejected(sb):
    with pytest.raises(Forbidden):
        sb.resolve("R/link")
    with pytest.raises(Forbidden):
        sb.resolve("R/link/anything", must_exist=False)
    with pytest.raises(Forbidden):
        sb.resolve("R/filelink", must_exist=False)


def test_nul_and_empty_rejected(sb):
    for bad in ["R/a\x00b", "", "/", None]:
        with pytest.raises(SandboxError):
            sb.resolve(bad)


def test_must_exist(sb):
    with pytest.raises(NotFound):
        sb.resolve("R/missing")
    assert sb.resolve("R/missing", must_exist=False).name == "missing"


def test_unknown_root(sb):
    with pytest.raises(NotFound):
        sb.resolve("Other/a")


@pytest.mark.parametrize("bad", ["", ".", "..", "a/b", "a\x00", "x" * 300, None])
def test_validate_name_rejects(bad):
    with pytest.raises(SandboxError):
        validate_name(bad)


def test_validate_name_accepts():
    assert validate_name("photo (1).jpg") == "photo (1).jpg"
