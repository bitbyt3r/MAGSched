import json
import time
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
        "links": [
            {"id": 40, "source_content_type": "custom_list.customlistitem", "source_object_id": 8,
             "target_content_type": "schedule.session", "target_object_id": 31, "rank": 2.0},
            {"id": 41, "source_content_type": "schedule.session", "source_object_id": 31,
             "target_content_type": "uri_resource.pdffile", "target_object_id": 5, "rank": 0.0},
        ],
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
    # Only links between things that are mirrored: the one to a PDF is left out.
    assert [x.serialize() for x in source.list_links()] == [{
        "id": "40", "source_type": "list-items", "source": "8", "target_type": "sessions", "target": "31", "rank": 2.0}]


class FakeSource:
    """Stands in for Guidebook: each kind of content either lists or fails."""

    def __init__(self, failing=()):
        self.failing = set(failing)
        self.asked = []
        self.deadline = None

    def _list(self, name, records):
        self.asked.append(name)
        if name in self.failing:
            raise TimeoutError("out of time")
        return iter(records)

    def list_custom_lists(self):
        return self._list("lists", [models.CustomList(id="1", name="Guests", items=[])])

    def list_list_items(self):
        return self._list("list_items", [models.ListItem(id="2", name="A", image="https://x/a.png")])

    def list_maps(self):
        return self._list("maps", [models.Map(id="3", name="M", image="https://x/m.png", rank=0)])

    def list_links(self):
        return self._list("links", [models.Link(id="4", source_type="list-items", source="2",
                                                 target_type="sessions", target="7", rank=0)])


def ok_download(url):
    return b"x", "image/png"


def test_refresh_content_keeps_previous_when_guidebook_fails():
    previous = {"lists": [{"id": "9", "name": "Old", "items": []}], "content_fetched": {"lists": 5}}
    source = FakeSource(failing=["lists"])
    content, fetched = loader.refresh_content(source, previous, FakeStore(), ok_download, float("inf"), now=10_000)
    assert content["lists"] == previous["lists"] and fetched["lists"] == 5
    # Stalest first: the two never fetched were tried before the one that had been.
    assert source.asked == ["list_items", "maps", "links", "lists"]
    assert content["maps"][0]["image"].startswith("/media/") and fetched["maps"] == 10_000
    assert source.deadline is None


def test_refresh_content_goes_on_past_a_kind_guidebook_refuses():
    source = FakeSource()
    source.list_links = lambda: (_ for _ in ()).throw(RuntimeError("GET links returned 403"))
    content, fetched = loader.refresh_content(source, {}, FakeStore(), ok_download, float("inf"), now=10_000)
    assert content["links"] == [] and "links" not in fetched
    assert content["lists"][0]["name"] == "Guests" and fetched["maps"] == 10_000


def test_refresh_content_skips_what_is_fresh():
    previous = {"maps": [{"id": "3"}], "content_fetched": dict.fromkeys(loader.CONTENT, 9_000)}
    source = FakeSource()
    content, fetched = loader.refresh_content(source, previous, FakeStore(), ok_download, float("inf"), now=10_000)
    assert source.asked == [] and content["maps"] == [{"id": "3"}] and fetched["maps"] == 9_000
    loader.refresh_content(source, previous, FakeStore(), ok_download, float("inf"), now=20_000)
    assert sorted(source.asked) == ["links", "list_items", "lists", "maps"]


def test_refresh_content_comes_back_for_uncopied_media():
    source = FakeSource()
    content, fetched = loader.refresh_content(source, {}, FakeStore(), ok_download, deadline=0, now=10_000)
    assert content["maps"][0]["image"] is None and "maps" not in fetched
    assert fetched["lists"] == 10_000  # nothing to copy there, so it is done
    # No media store at all: content still goes out, without images.
    content, _ = loader.refresh_content(FakeSource(), {}, None, ok_download, float("inf"), now=10_000)
    assert content["list_items"][0]["name"] == "A" and content["list_items"][0]["image"] is None


def test_guidebook_stops_at_deadline_and_refuses_partial_listings():
    import pytest
    from guidebook import Guidebook
    source = Guidebook("key", "5")
    source.deadline = 0
    with pytest.raises(TimeoutError):
        list(source.list_all("maps"))

    class Response:
        status_code = 403

    source.deadline = None
    source.get = lambda url: Response()
    with pytest.raises(RuntimeError):
        list(source.list_all("maps"))


def test_guidebook_resumes_from_pages_already_fetched():
    import pytest
    import guidebook
    guidebook.PAGES.clear()
    served = []

    class Response:
        def __init__(self, status, body=None):
            self.status_code, self.body, self.headers = status, body, {}

        def json(self):
            return self.body

    pages = {
        "https://g/maps?guide=5": {"results": [{"id": 1}], "next": "https://g/maps?page=2"},
        "https://g/maps?page=2": {"results": [{"id": 2}], "next": None},
    }
    limited = {"https://g/maps?page=2"}

    class Session:
        headers = {}

        def get(self, url):
            served.append(url)
            return Response(429) if url in limited else Response(200, pages[url])

    source = guidebook.Guidebook("key", "5", baseurl="https://g/", page_ttl=60)
    source.session = Session()
    source.deadline = time.monotonic() + 0.1
    with pytest.raises(TimeoutError):
        list(source.list_all("maps"))
    # The next run: page one is not asked for again, and the listing completes.
    limited.clear()
    served.clear()
    again = guidebook.Guidebook("key", "5", baseurl="https://g/", page_ttl=60)
    again.session = Session()
    assert [x["id"] for x in again.list_all("maps")] == [1, 2]
    assert served == ["https://g/maps?page=2"]
    # Without a ttl every page is fetched fresh.
    served.clear()
    fresh = guidebook.Guidebook("key", "5", baseurl="https://g/")
    fresh.session = Session()
    list(fresh.list_all("maps"))
    assert len(served) == 2
    guidebook.PAGES.clear()


def test_lambda_exits_cleanly_when_out_of_time(monkeypatch):
    import sys
    import types

    class Client:
        def __init__(self):
            self.puts = []

        def get_object(self, **kwargs):
            raise RuntimeError("AccessDenied")

        def put_object(self, **kwargs):
            self.puts.append(kwargs["Key"])

    client = Client()
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=lambda name: client))

    class Context:
        def get_remaining_time_in_millis(self):
            return 120000

    def out_of_time(previous, deadline, schedule_deadline=None):
        raise TimeoutError("rate limited")

    monkeypatch.setattr(loader, "load", out_of_time)
    result = loader.lambda_handler({}, Context())
    assert result["statusCode"] == 200 and "unfinished" in result["body"]
    assert client.puts == []  # nothing half-built is written


def test_guidebook_paces_requests_and_forgets_published_listings():
    import guidebook
    guidebook.PAGES.clear()
    starts = []

    class Response:
        status_code, headers = 200, {}

        def __init__(self, url):
            self.url = url

        def json(self):
            return {"results": [], "next": "https://g/sessions/?page=2" if self.url.endswith("guide=5") else None}

    class Session:
        headers = {}

        def get(self, url):
            starts.append(time.monotonic())
            return Response(url)

    source = guidebook.Guidebook("key", "5", baseurl="https://g/", page_ttl=60, interval=0.05)
    source.session = Session()
    list(source.list_all("sessions"))
    list(source.list_all("maps"))
    assert len(starts) == 3 and all(b - a >= 0.045 for a, b in zip(starts, starts[1:]))
    source.forget("sessions")
    assert list(guidebook.PAGES) == ["https://g/maps?guide=5"]
    # Pacing never sleeps past the deadline.
    import pytest
    source.interval, source.deadline = 60, time.monotonic() + 1
    with pytest.raises(TimeoutError):
        source.get("https://g/x")
    guidebook.PAGES.clear()
