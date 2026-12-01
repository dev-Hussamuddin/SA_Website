"""Approved limits for generating new SA drafts."""
STANDARD_BLOCK_SIZE = 30
MAX_BLOCK_SIZE = 35
INITIAL_ROOM_BLOCKS = 2
MAX_ROOM_BLOCKS = 3
MAX_ROOM_CLASSES = 2


def next_block_size(waiting, free_seats, standard=STANDARD_BLOCK_SIZE, maximum=MAX_BLOCK_SIZE):
    """Extend a standard block only when the remaining tail fits in that block."""
    if waiting <= maximum:
        return min(waiting, free_seats)
    return min(standard, free_seats)
