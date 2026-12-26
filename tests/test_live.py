"""Live tests against tests/fixture/app.py, an off-screen AppKit app of our own: nothing on the user's screen is touched
and nothing comes forward. They need Accessibility, so they skip where it isn't granted (CI)."""
import pytest

from fixture import drive
from fixture.drive import Fixture
from provenance_cua import ax

pytestmark = pytest.mark.skipif(not ax.trusted(), reason="needs Accessibility")



@pytest.fixture(scope="module")
def guard():
    """Nothing may reach an app that isn't ours, and no window of ours may reach a display."""
    with pytest.MonkeyPatch.context() as mp:
        drive.install_guard(mp)
        yield


@pytest.fixture(autouse=True)
def no_strays(guard):
    drive.strays()
    yield
    assert drive.strays() == []


@pytest.fixture(scope="module")
def app(guard, tmp_path_factory):
    f = Fixture(tmp_path_factory.mktemp("fx"), "--rows", "30")
    yield f
    f.close()


def test_click_reaches_the_app(app):
    out = app("click", "find=save")
    assert "pressed Save" in out
    assert app.log("press")[-1]["title"] == "Save"


def test_disabled_and_silent_buttons(app):
    assert "no change" in app("click", "text=Silent")
    assert app.log("press")[-1]["title"] == "Silent"


def test_typing_and_choosing(app):
    app("type", "text=Name", "héllo wörld")
    assert app.log("text")[-1]["value"] == "héllo wörld"
    app("select", "text=Size", "Large")
    assert app.log("popup")[-1]["title"] == "Large"
    app("check", "text=Bold")
    last = app.log("press")[-1]
    assert (last["title"], last["state"]) == ("Bold", 1)


def test_sheet_opens_and_enter_presses_its_default(app):
    out = app("click", "text=Open Sheet")
    assert "Discard the draft?" in out and "Notes" not in out
    app("press", "Enter")
    assert app.log("sheet")[-1]["title"] == "Discard"
