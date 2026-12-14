import datetime
import time

import requests

import models


# Pages already fetched, by URL: (time.monotonic() when fetched, parsed body). Module level so that it
# outlives one invocation of a warm Lambda: a run that Guidebook rate limits to a crawl stops before
# its timeout, and the next run carries on from the pages this one got instead of starting over.
PAGES = {}


class Guidebook:
    def __init__(self, apikey, guide, baseurl="https://builder.guidebook.com/open-api/v1/", page_ttl=0):
        # Seconds a fetched page stays good for (0: always fetch).
        self.page_ttl = page_ttl
        if not apikey:
            raise ValueError("A Guidebook API key is required")
        self.guide = guide
        self.baseurl = baseurl
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"JWT {apikey}"
        self.global_delay = 0.01
        # time.monotonic() after which no further request is started (None: no limit).
        self.deadline = None

    def get(self, url, max_retries=10):
        delay = 0.25
        result = None
        for _ in range(max_retries + 1):
            if self.deadline is not None and time.monotonic() > self.deadline:
                raise TimeoutError(f"Out of time before GET {url}")
            time.sleep(self.global_delay)
            result = self.session.get(url)
            print("GET", result.status_code, url)
            if result.status_code in [200, 201, 204, 400, 401, 403, 404, 405]:
                # These codes are a final result to the request; others are ephemeral and get retried
                if result.status_code == 200:
                    # Speed back up once Guidebook is answering again
                    self.global_delay = max(self.global_delay / 2, 0.01)
                return result
            if result.status_code == 429:
                # Server has asked us to slow down
                self.global_delay = min(self.global_delay * 2, 10)
                try:
                    delay = max(delay, float(result.headers.get("Retry-After", 0)))
                except ValueError:
                    pass
            if self.deadline is not None and time.monotonic() + delay > self.deadline:
                # Waiting would run past the deadline; stop while there is still time to exit cleanly.
                raise TimeoutError(f"Out of time retrying GET {url} (last status {result.status_code})")
            time.sleep(delay)
            delay *= 2
        raise RuntimeError(f"Failed to GET {url} (got {result.status_code} after {max_retries} retries)")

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

    def list_maps(self):
        for guide_map in self.list_all("maps"):
            yield models.Map(
                id=str(guide_map.get("id")),
                name=guide_map.get("name"),
                description=guide_map.get("description"),
                image=guide_map.get("image"),
                rank=guide_map.get("rank") or 0,
            )
