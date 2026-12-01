"""Static checks for the native WeChat Mini Program project layout."""
import json
import re
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent / "miniprogram"
COMPONENTS = {"view", "text", "input", "button", "picker", "switch", "scroll-view", "block"}


def test_project_pages_and_configs_are_loadable():
    project = json.loads((ROOT / "project.config.json").read_text())
    app = json.loads((ROOT / "app.json").read_text())
    assert project["compileType"] == "miniprogram"
    assert project["setting"]["urlCheck"] is True
    for page in app["pages"]:
        for extension in ("js", "json", "wxml", "wxss"):
            assert (ROOT / f"{page}.{extension}").is_file()


def test_wxml_is_well_formed_and_handlers_exist():
    for wxml in ROOT.glob("pages/*/*.wxml"):
        source = wxml.read_text()
        xml = re.sub(r"\bwx:else(?=[ >])", 'wx:else=""', source)
        tree = ElementTree.fromstring('<root xmlns:wx="urn:wx">' + xml + '</root>')
        assert {node.tag for node in tree.iter()} <= COMPONENTS | {"root"}
        js = wxml.with_suffix(".js").read_text()
        for handler in re.findall(r"\bbind(?:tap|input|change)=\"(\w+)\"", source):
            assert re.search(r"\b" + handler + r"\s*\(", js), handler
