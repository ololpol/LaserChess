"""Shared test fixtures."""

from laserchess.setups import get_setup


def small_setup():
    """The original 8x8 board with red's mirror turned to give red a win in one.

    Moving the mirror from (2, 6) to (3, 7) sends red's beam north into the
    double mirror, which turns it east into blue's king. Tests rely on that win
    and on the exact layout, so they use this rather than the default board.
    """
    setup = get_setup("original-8x8")
    next(piece for piece in setup["pieces"] if piece["id"] == "red-mirror")["orientation"] = 1
    return setup
