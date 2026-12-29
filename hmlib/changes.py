"""What each version of hm asks of a project that has an older one. A version says that about itself, here, before
its release: a test and packaging/release.sh want a line for its number. docs/development.md says which kind is right."""
from typing import NamedTuple

LIVE = "live"         # its scripts work in the project as it runs
RESTART = "restart"   # the project has to stop and start once
MOVE = "move"         # it needs a new container, so programs that were installed by hand are lost
KINDS = (LIVE, RESTART, MOVE)   # who skips versions needs the last of their kinds


class Change(NamedTuple):
    kind: str
    security: bool = False   # it closes a hole that a project has until it gets this version. hm ls then says so in red


CHANGES = {
    "0.3.0": Change(MOVE),   # the first one with a version for every project. Those of 0.2 have to move
}
