import datetime
import time

import requests

import models


# Pages already fetched, by URL: (time.monotonic() when fetched, parsed body). Module level so that it
# outlives one invocation of a warm Lambda: a run that Guidebook rate limits to a crawl stops before
# its timeout, and the next run carries on from the pages this one got instead of starting over.
PAGES = {}


# Guidebook's name for what a link joins -> the collection it is served in here.
LINKABLE = {"schedule.session": "sessions", "custom_list.customlistitem": "list-items"}


class Guidebook:
    def __init__(self, apikey, guide, baseurl="https://builder.guidebook.com/open-api/v1/", page_ttl=0, interval=0):
        # Seconds a fetched page stays good for (0: always fetch).
        self.page_ttl = page_ttl
        # Least seconds between the starts of two requests. Guidebook allows a burst of a few dozen
        # and then refuses everything for a while, so it is cheaper never to burst.
        self.interval = interval
        self.last_request = None
        if not apikey:
            raise ValueError("A Guidebook API key is required")
        self.guide = guide
        self.baseurl = baseurl
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"JWT {apikey}"
        # time.monotonic() after which no further request is started (None: no limit).
        self.deadline = None

    def get(self, url, max_retries=10):
        delay = 0.25
        result = None
        for _ in range(max_retries + 1):
            self.wait(self.pause(), f"before GET {url}")
            self.last_request = time.monotonic()
            result = self.session.get(url)
            print("GET", result.status_code, url)
            if result.status_code in [200, 201, 204, 400, 401, 403, 404, 405]:
                # These codes are a final result to the request; others are ephemeral and get retried
                return result
            if result.status_code == 429:
                # Asked to slow down. Every request made while refused seems to count against us
                # too, so wait at least as long as Guidebook usually takes to answer again.
                delay = max(delay, 5.0)
                try:
                    delay = max(delay, float(result.headers.get("Retry-After", 0)))
                except ValueError:
                    pass
            self.wait(delay, f"retrying GET {url} (last status {result.status_code})")
            delay *= 2
        raise RuntimeError(f"Failed to GET {url} (got {result.status_code} after {max_retries} retries)")

    def pause(self):
        """Seconds until the next request may start."""
        if self.last_request is None:
            return 0
        return max(0.0, self.last_request + self.interval - time.monotonic())

    def wait(self, seconds, what):
        # Never sleep past the deadline: stop while there is still time to exit cleanly.
        if self.deadline is not None and time.monotonic() + seconds > self.deadline:
            raise TimeoutError(f"Out of time {what}")
        time.sleep(seconds)

    def forget(self, *paths):
        """Drop the kept pages of these listings, so that they are fetched fresh next time."""
        for url in list(PAGES):
            if url[len(self.baseurl):].split("?")[0].rstrip("/") in paths:
                del PAGES[url]

    def list_all(self, path, guide_filter="guide"):
        next_url = f"{self.baseurl}{path}"
        if self.guide:
            next_url += f"?{guide_filter}={self.guide}"
        while next_url:
            data = self.get_page(next_url)
            yield from data.get("results", [])
            next_url = data.get("next")

    def get_page(self, url):
        hit = PAGES.get(url)
        if hit and time.monotonic() - hit[0] < self.page_ttl:
            return hit[1]
        result = self.get(url)
        if result.status_code != 200:
            # A partial listing must not pass for the whole one: it would drop the rest from the cache.
            raise RuntimeError(f"GET {url} returned {result.status_code}")
        PAGES[url] = (time.monotonic(), result.json())
        return PAGES[url][1]

    def list_sessions(self):
        for session in self.list_all("sessions"):
            yield models.Session(
                str(session.get("id")),
                # 2017-09-18T22:13:25.766623+0000
                datetime.datetime.strptime(session.get("start_time"), "%Y-%m-%dT%H:%M:%S.%f%z"),
                datetime.datetime.strptime(session.get("end_time"), "%Y-%m-%dT%H:%M:%S.%f%z"),
                session.get("all_day"),
                session.get("name"),
                session.get("description_html"),
                [str(x) for x in session.get("locations")],
                [str(x) for x in session.get("schedule_tracks")],
                session.get("image")
            )

    def list_locations(self):
        for location in self.list_all("locations"):
            yield models.Location(str(location.get("id")), location.get("name"))

    def list_tracks(self):
        for track in self.list_all("schedule-tracks"):
            yield models.Track(str(track.get("id")), track.get("name"))

    def list_custom_lists(self):
        # A relation places one item in one list; its rank is the display order there.
        ranked = {}
        for relation in self.list_all("custom-list-item-relations", "custom_list__guide"):
            ranked.setdefault(relation.get("custom_list"), []).append(
                (relation.get("rank") or 0, relation.get("custom_list_item"))
            )
        for custom_list in self.list_all("custom-lists"):
            yield models.CustomList(
                id=str(custom_list.get("id")),
                name=custom_list.get("name"),
                items=[str(item) for _, item in sorted(ranked.get(custom_list.get("id"), []))],
            )

    def list_list_items(self):
        for item in self.list_all("custom-list-items"):
            yield models.ListItem(
                id=str(item.get("id")),
                name=item.get("name"),
                subtitle=item.get("subtitle"),
                description=item.get("description_html"),
                lists=[str(x) for x in item.get("custom_lists") or []],
                locations=[str(x) for x in item.get("locations") or []],
                image=item.get("image"),
                thumbnail=item.get("thumbnail"),
                contact_email=item.get("contact_email"),
            )

    def list_links(self):
        for link in self.list_all("links"):
            source_type = LINKABLE.get(link.get("source_content_type"))
            target_type = LINKABLE.get(link.get("target_content_type"))
            # A link can also point at a PDF, a web view or a video, none of which are mirrored.
            if source_type and target_type:
                yield models.Link(
                    id=str(link.get("id")),
                    source_type=source_type,
                    source=str(link.get("source_object_id")),
                    target_type=target_type,
                    target=str(link.get("target_object_id")),
                    rank=link.get("rank") or 0,
                )

    def list_maps(self):
        for guide_map in self.list_all("maps"):
            yield models.Map(
                id=str(guide_map.get("id")),
                name=guide_map.get("name"),
                description=guide_map.get("description"),
                image=guide_map.get("image"),
                rank=guide_map.get("rank") or 0,
            )
