from pydantic import BaseModel

from models.clean import CleanStr


class Amenity(BaseModel):
    """A facility a project offers — pool, gym, security, school.

    A shared vocabulary, not a per-project label: the source publishes a fixed
    list with stable ids whose names map one-to-one onto them, so comparing two
    projects on a facility is an equality test rather than a text match.
    """

    source: str
    source_id: str
    name: CleanStr
