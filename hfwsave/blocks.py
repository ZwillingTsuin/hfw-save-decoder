"""Access to the blocks of a decoded tree, with a clear error when one is not there."""


class MissingBlock(KeyError):
    """A block the caller needs was not decoded. A KeyError, so older `except KeyError` code still works."""

    def __init__(self, name):
        super().__init__(name)
        self.block = name

    def __str__(self):
        return f"the block {self.block} of this save could not be read"


def block(tree, name):
    value = tree.get(name)
    if value is None:
        raise MissingBlock(name)
    return value
