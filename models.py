import datetime
from typing import List


class Track:
    @classmethod
    def extract(cls, data: dict):
        return cls(
            data.get("id"),
            data.get("name")
        )

    def __init__(self, id: str, name: str):
        self.id = id
        self.name = name

    def serialize(self):
        return {
            "id": self.id,
            "name": self.name
        }


class Location(Track):
    pass


class Session:
    @classmethod
    def extract(cls, data: dict):
        return cls(
            data.get("id"),
            datetime.datetime.fromisoformat(data.get("start_time")),
            datetime.datetime.fromisoformat(data.get("end_time")),
            data.get("all_day"),
            data.get("name"),
            data.get("description"),
            data.get("locations"),
            data.get("tracks"),
            data.get("image")
        )

    def __init__(
        self,
        id: str,
        start_time: datetime.datetime,
        end_time: datetime.datetime,
        all_day: bool,
        name: str,
        description: str,
        locations: List[str],
        tracks: List[str],
        image: str = None
    ):
        self.id = id
        self.start_time = start_time
        self.end_time = end_time
        self.all_day = all_day
        self.name = name
        self.description = description
        self.locations = locations
        self.tracks = tracks
        self.image = image
        for label, value in [("start_time", start_time), ("end_time", end_time)]:
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"Session {id} has a naive {label}")

    def serialize(self):
        return {
            "id": self.id,
            "start_time": self.start_time.isoformat(),
            "end_time": self.end_time.isoformat(),
            "all_day": self.all_day,
            "name": self.name,
            "description": self.description,
            "locations": self.locations,
            "tracks": self.tracks,
            "image": self.image
        }


class Record:
    """Guide content that is not part of the schedule: plain fields in, the same fields out."""
    fields = ()

    @classmethod
    def extract(cls, data: dict):
        return cls(**data)

    def __init__(self, **data):
        for field in self.fields:
            setattr(self, field, data.get(field))

    def serialize(self):
        return {field: getattr(self, field) for field in self.fields}


class CustomList(Record):
    # items: ListItem ids in the order the guide displays them
    fields = ("id", "name", "items")


class ListItem(Record):
    fields = ("id", "name", "subtitle", "description", "lists", "locations", "image", "thumbnail", "contact_email")


class Link(Record):
    # One direction of a link between two things in the guide, shown on its source. The types are
    # the names of the collections here that the ids belong to.
    fields = ("id", "source_type", "source", "target_type", "target", "rank")


class Map(Record):
    fields = ("id", "name", "description", "image", "rank")
