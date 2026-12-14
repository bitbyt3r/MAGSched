import json
import xml.etree.ElementTree as ET

import loader
import models


def load_fixture_models():
    with open(__file__.replace("test_loader.py", "fixture_cache.json")) as f:
        data = json.load(f)
    return (
        [models.Session.extract(x) for x in data["sessions"]],
        [models.Location.extract(x) for x in data["locations"]],
        [models.Track.extract(x) for x in data["tracks"]],
    )


def test_build_outputs():
    sessions, locations, tracks = load_fixture_models()
    cache, xml = loader.build_outputs(sessions, locations, tracks)
    assert len(cache["sessions"]) == 17
    assert len(cache["locations"]) == 2
    assert len(cache["tracks"]) == 1
    # The cache round-trips through the models unchanged
    assert models.Session.extract(cache["sessions"][0]).serialize() == cache["sessions"][0]
    schedule = ET.fromstring(xml)
    assert len(schedule.findall(".//event")) == 15


def test_build_outputs_includes_guide_content():
    sessions, locations, tracks = load_fixture_models()
    content = {
        "lists": [models.CustomList(id="10", name="Guests", items=["101"])],
        "maps": [models.Map(id="6", name="Atrium", image="/media/x.png", rank=0)],
    }
    cache, _ = loader.build_outputs(sessions, locations, tracks, content)
    assert cache["lists"] == [{"id": "10", "name": "Guests", "items": ["101"]}]
    assert cache["maps"][0]["image"] == "/media/x.png"
    assert cache["list_items"] == []
    assert models.Map.extract(cache["maps"][0]).serialize() == cache["maps"][0]


class FakeStore:
    def __init__(self, keys=()):
        self.keys = set(keys)
        self.puts = []

    def put(self, key, body, content_type):
        self.puts.append((key, body, content_type))
        self.keys.add(key)


def test_mirror_media_copies_once_and_rewrites():
    url = "https://mediacdn.guidebook.com/upload/1/abc.PNG?x=1"
    key = loader.media_key(url)
    assert key.endswith(".png") and len(key) == 36
    items = [models.ListItem(id="1", image=url, thumbnail=url), models.Map(id="2", image=None)]
    store = FakeStore()
    calls = []

    def download(u):
        calls.append(u)
        return b"bytes", "image/png"

    loader.mirror_media(items, store, download, deadline=float("inf"))
    assert calls == [url]  # the second reference reuses the copy
    assert store.puts == [(key, b"bytes", "image/png")]
    assert items[0].image == items[0].thumbnail == f"/media/{key}"
    assert items[1].image is None


def test_mirror_media_never_leaks_source_urls():
    def failing(u):
        raise RuntimeError("guidebook is down")

    already = "https://example.com/a.jpg"
    late = [models.Map(id="1", image="https://example.com/b.jpg"), models.Map(id="2", image=already)]
    store = FakeStore([loader.media_key(already)])
    loader.mirror_media(late, store, failing, deadline=0)  # out of time: nothing is downloaded
    assert late[0].image is None
    assert late[1].image == f"/media/{loader.media_key(already)}"
    broken = [models.Map(id="3", image="https://example.com/c.jpg")]
    loader.mirror_media(broken, FakeStore(), failing, deadline=float("inf"))
    assert broken[0].image is None


def test_guidebook_content_parsing():
    from guidebook import Guidebook
    source = Guidebook("key", "5")
    pages = {
        "custom-list-item-relations": [
            {"custom_list": 1, "custom_list_item": 8, "rank": 2.0},
            {"custom_list": 1, "custom_list_item": 9, "rank": 1.0},
        ],
        "custom-lists": [{"id": 1, "name": "Guests"}, {"id": 2, "name": "Empty"}],
        "custom-list-items": [{"id": 8, "name": "A", "description_html": "<p>x</p>", "custom_lists": [1],
                               "locations": [3], "image": "http://i/a.png", "thumbnail": None}],
        "maps": [{"id": 6, "name": "Atrium", "description": None, "image": "http://i/m.png", "rank": None}],
    }
    asked = []

    def list_all(path, guide_filter="guide"):
        asked.append((path, guide_filter))
        return iter(pages[path])

    source.list_all = list_all
    lists = [x.serialize() for x in source.list_custom_lists()]
    assert lists == [{"id": "1", "name": "Guests", "items": ["9", "8"]}, {"id": "2", "name": "Empty", "items": []}]
    assert ("custom-list-item-relations", "custom_list__guide") in asked
    item = next(source.list_list_items()).serialize()
    assert item["description"] == "<p>x</p>" and item["lists"] == ["1"] and item["locations"] == ["3"]
    assert next(source.list_maps()).serialize() == {
        "id": "6", "name": "Atrium", "description": None, "image": "http://i/m.png", "rank": 0}
