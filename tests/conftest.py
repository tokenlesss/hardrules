import pytest
import tools as stand_ins

from hardrules import Rules


@pytest.fixture(autouse=True)
def _clean(tmp_path_factory, monkeypatch):
    stand_ins.ran.clear()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))  # never the real usage counts


@pytest.fixture
def guarded(tmp_path):
    """guarded("Never ...") gives the Rules and every stand-in tool, by name."""

    def make(text, **options):
        rules = Rules(text, root=tmp_path, **options)
        return rules, {tool.__name__: tool for tool in rules.guard(stand_ins.ALL)}

    return make
