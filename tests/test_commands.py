import hashlib

import pytest

import commands
import life


def cells(text, cid="c1"):
    return set(commands.parse(cid, text).cells)


def at(name, x, y):
    return set(life.place(life.PATTERNS[name], x, y))


def test_glider_defaults_to_se():
    c = commands.parse("c", "glider 10,20")
    assert c.kind == "glider" and c.desc == "glider 10,20 se"
    assert set(c.cells) == at("glider_se", 10, 20)


@pytest.mark.parametrize("d", ["ne", "nw", "se", "sw"])
def test_glider_directions(d):
    assert cells(f"glider 3,4 {d}") == at(f"glider_{d}", 3, 4)


@pytest.mark.parametrize("name", ["block", "blinker", "rpent", "acorn"])
def test_named_patterns(name):
    assert cells(f"{name} 50,30") == at(name, 50, 30)


def test_case_insensitive_and_spacing():
    assert cells("GLIDER 1 , 2 NW") == at("glider_nw", 1, 2)
    assert cells("Block 7,8") == at("block", 7, 8)


def test_direction_needs_a_word_boundary():
    assert commands.parse("c", "glider 3,4 neat").desc == "glider 3,4 se"


def test_command_can_appear_mid_sentence():
    assert cells("love this! glider 5,6 sw please") == at("glider_sw", 5, 6)


def test_first_valid_command_wins():
    assert commands.parse("c", "block 1,1 then glider 5,5").kind == "block"
    assert commands.parse("c", "glider 5,5 then block 1,1").kind == "glider"


def test_invalid_command_is_skipped_for_a_later_valid_one():
    assert commands.parse("c", "glider 200,5 block 3,3").desc == "block 3,3"


@pytest.mark.parametrize("text", ["block 128,0", "block 0,72", "glider 999,1", "acorn -1,5"])
def test_out_of_range_falls_back_to_random(text):
    assert commands.parse("c", text).kind == "random"


def test_edge_coordinates_wrap():
    assert cells("block 127,71") == {(127, 71), (0, 71), (127, 0), (0, 0)}


def test_cells_command():
    c = commands.parse("c", "cells 1,2 3,4  5 , 6")
    assert c.kind == "cells" and set(c.cells) == {(1, 2), (3, 4), (5, 6)}


def test_cells_max_25():
    ok = "cells " + " ".join(f"{i},{i}" for i in range(25))
    too_many = "cells " + " ".join(f"{i},{i}" for i in range(26))
    assert commands.parse("c", ok).kind == "cells"
    assert commands.parse("c", too_many).kind == "random"


def test_cells_with_one_bad_coordinate_is_invalid():
    assert commands.parse("c", "cells 1,1 200,1").kind == "random"


def test_non_ascii_digits_are_not_coordinates():
    assert commands.parse("c", "block ١,٢").kind == "random"  # Arabic-Indic digits


def test_word_must_stand_alone():
    assert commands.parse("c", "myglider 1,2").kind == "random"


def test_random_patch_is_deterministic():
    a, b = commands.parse("Ugx1", "hello universe"), commands.parse("Ugx1", "hello universe")
    assert a == b
    assert commands.parse("Ugx2", "hello universe") != a
    assert commands.parse("Ugx1", "hello universe!") != a


def test_random_patch_matches_the_published_formula():
    cid, text = "UgxTEST123", "hello universe"
    d = hashlib.blake2b((cid + text).encode("utf-8"), digest_size=32).digest()
    x, y = int.from_bytes(d[0:2], "big") % 128, int.from_bytes(d[2:4], "big") % 72
    bits = int.from_bytes(d[4:8], "big")
    expected = {((x + i % 5) % 128, (y + i // 5) % 72) for i in range(25) if bits >> i & 1}
    c = commands.parse(cid, text)
    assert c.kind == "random" and set(c.cells) == expected and c.desc == f"random 5x5 at {x},{y}"
    # Golden value so the formula cannot drift silently.
    assert c.desc == "random 5x5 at 45,46" and len(c.cells) == 14


def test_random_patch_fits_in_5x5_window():
    for i in range(200):
        c = commands.parse(f"id{i}", "x")
        x0, y0 = map(int, c.desc.rsplit(" ", 1)[1].split(","))
        for x, y in c.cells:
            assert (x - x0) % 128 < 5 and (y - y0) % 72 < 5


def test_random_with_a_spot_puts_the_comments_patch_there():
    text = "purple random 46 56"
    c = commands.parse("c7", text)
    d = hashlib.blake2b(("c7" + text).encode("utf-8"), digest_size=32).digest()
    bits = int.from_bytes(d[4:8], "big")  # the same bits as its patch anywhere else: only the spot is chosen
    assert c.kind == "random" and c.desc == "random 5x5 at 46,56" and c.color == "purple"
    assert set(c.cells) == {(46 + i % 5, 56 + i // 5) for i in range(25) if bits >> i & 1}
    for said in ("random 46,56", "Random (46, 56)", "random at 46,56", "random 46x56", "random 5x5 at 46,56",
                 "random 5x5 46 56", "hi! random 46 56 please"):
        assert commands.parse("c7", said).desc == "random 5x5 at 46,56", said
    assert commands.parse("c7", "random 5 5").desc == "random 5x5 at 5,5"
    for said in ("random", "random 5x5", "random 5x5 please", "randomly 46 56", "random 128,0", "random -1,5"):
        c = commands.parse("c7", said)
        assert c.kind == "random" and c == commands.random_patch("c7", said), said  # no spot: the comment's own
    assert commands.parse("c7", "random 3,4 then glider 5,5").kind == "random"  # the earliest command wins
    assert commands.parse("c7", "glider 5,5 then random 3,4").kind == "glider"
    assert commands.parse("c7", "random 3,4 in 1h").delay_s == 3600
    assert commands.parse("c7", "random 3,4 black").erase  # named in words: black erases it
    wrapped = commands.parse("c7", "random 126,70")  # runs past the corner: wraps, as the patterns do
    assert all(0 <= x < 128 and 0 <= y < 72 for x, y in wrapped.cells)


def test_a_color_word_anywhere_paints_the_move_and_changes_nothing_else():
    plain, blue = commands.parse("c1", "glider 10,20 ne"), commands.parse("c1", "glider 10,20 ne BLUE please")
    assert plain.color is None and blue.color == "blue"
    assert blue.cells == plain.cells and blue.desc == plain.desc  # the same move, only painted
    assert commands.parse("c1", "red then pink: block 3,4").color == "red"  # the first color word
    hi = commands.parse("c9", "hi pink")  # no command: its random patch is painted
    assert hi.kind == "random" and hi.color == "pink"
    assert hi.cells == commands.parse("c9", "hi pink").cells
    for text in ("Fred's redo", "bluebird", "green block 3,4", "black block 3,4"):  # whole words, and only the paints
        assert commands.parse("c1", text).color is None
    assert set(commands.COLORS) == {"red", "orange", "yellow", "blue", "purple", "pink", "cyan"}


def test_a_pattern_named_without_coordinates_is_placed_at_the_comments_spot():
    r = commands.random_patch("c9", "block")  # the spot a random patch from this comment would use
    x, y = (int(v) for v in r.desc.split(" at ")[1].split(","))
    assert commands.parse("c9", "block").desc == f"block {x},{y}"
    assert commands.parse("c9", "block").cells == cells_at("block", x, y)
    assert commands.parse("c1", "glider").desc.endswith(" se") and commands.parse("c1", "Glider NE").desc.endswith(" ne")
    paint = commands.parse("c1", "acorn red")
    assert paint.kind == "acorn" and paint.color == "red"
    assert commands.parse("c1", "i love a block, then glider 5,5").desc == "glider 5,5 se"  # coordinates win
    for text in ("blocks", "myglider", "acorn -1,5", "block ١,٢", "block 128,0", "hello"):
        assert commands.parse("c1", text).kind == "random", text


def cells_at(name, x, y):
    import life
    return tuple(sorted(set(life.place(life.PATTERNS[name], x, y, (life.H, life.W)))))


@pytest.mark.parametrize("text", ["acorn 15x15 orange", "Acorn 15X15", "acorn 15 15", "acorn (15, 15)", "acorn 15,15"])
def test_a_patterns_coordinates_can_be_written_other_ways(text):
    assert commands.parse("c1", text).desc == "acorn 15,15"


def test_cells_still_need_commas():
    assert commands.parse("c1", "cells 1 2 3 4").kind == "random"


@pytest.mark.parametrize("text,delay,kind", [
    ("rpent 1 hr", 3600, "rpent"), ("rpent 40,30 in 1h", 3600, "rpent"), ("hi in 30 min", 1800, "random"),
    ("glider 10,20 ne 90 minutes", 5400, "glider"), ("acorn red in 2 hours", 7200, "acorn"),
    ("block 5,5", 0, "block"), ("acorn 15x15", 0, "acorn"), ("in 99 hours block", 24 * 3600, "block")])
def test_a_time_in_a_message_schedules_its_move(text, delay, kind):
    cmd = commands.parse("c1", text)
    assert cmd.delay_s == delay and cmd.kind == kind
    assert commands.parse("c1", "rpent 40,30 in 1h").desc == "rpent 40,30"  # the time is not a coordinate


def test_black_with_a_named_pattern_erases_instead():
    plain = commands.parse("c1", "glider 40,20")
    for text in ("glider 40,20 black", "BLACK glider 40,20", "glider 40,20 black red"):
        e = commands.parse("c1", text)
        assert e.erase and e.cells == plain.cells and e.desc == plain.desc and e.color is None  # erasing: no paint
    assert commands.parse("c1", "block black").erase  # a bare pattern, at the comment's spot
    swath = commands.parse("c1", "cells 3,4 5,6 black")  # not a pattern: it adds its cells as usual
    assert swath.kind == "cells" and not swath.erase
    later = commands.parse("c1", "rpent 10,10 black in 1h")
    assert later.erase and later.delay_s == 3600
    assert not commands.parse("c1", "glider 40,20 blue").erase


def test_black_erases_a_random_patch_when_it_says_random():
    here = commands.parse("c1", "random 113,8 black")
    assert here.erase and here.desc == "random 5x5 at 113,8" and here.color is None
    painted = commands.parse("c1", "random 113,8 black cyan")
    assert painted.erase and painted.color is None  # erasing: no paint
    spot = commands.parse("c1", "random black")  # no spot: the comment's own
    assert spot.erase and spot.cells == commands.random_patch("c1", "random black").cells
    for text in ("black cats are cool", "randomly black", "cells 3,4 black"):
        assert not commands.parse("c1", text).erase, text  # "random" must be said, as a word of its own


def test_a_period_between_the_numbers_works_too():
    assert commands.parse("c1", "cyan glider 40.53").desc == "glider 40,53 se"
    assert commands.parse("c1", "Pink Blinker 98.33").desc == "blinker 98,33"
    assert commands.parse("c1", "random 46.56").desc == "random 5x5 at 46,56"


def test_black_without_a_pattern_never_erases():
    for text in ("black cats are cool", "hi black", "glider 40,20 blackbird", "blackout block 3,4"):
        assert not commands.parse("c1", text).erase, text
    hi = commands.parse("c9", "black cats are cool")  # the usual random patch: it adds cells
    assert hi.kind == "random" and hi.color is None


@pytest.mark.parametrize("text, desc, color", [
    ("8, 56 red", "random 5x5 at 8,56", "red"),  # from the live chat, Nov 25: a place on its own is where it goes
    ("1,1 red", "random 5x5 at 1,1", "red"),
    ("(8, 56)", "random 5x5 at 8,56", None),
    ("8,56 in 1h", "random 5x5 at 8,56", None),
    ("glider red 8,56", "glider 8,56 se", "red"),  # and a pattern named anywhere goes there
    ("Glider at 8, 56 Red", "glider 8,56 se", "red"),
    ("put a block at 10,20 please", "block 10,20", None),
    ("glider 5,5 then 1,1", "glider 5,5 se", None),  # a whole command still wins
])
def test_a_place_on_its_own_is_where_the_move_goes(text, desc, color):
    c = commands.parse("c", text)
    assert (c.desc, c.color) == (desc, color)
    if c.kind == "random":  # the comment's own patch, only moved there
        assert set(c.cells) == set(commands.random_patch("c", text, at=(int(desc.split()[-1].split(",")[0]),
                                                                       int(desc.split(",")[-1]))).cells)


@pytest.mark.parametrize("text", ["1,000 comments!", "2 '2 white", "12,5,7", "acorn -1,5", "block 128,0", "3.5,2",
                                  "hello"])
def test_numbers_that_are_not_a_place_leave_it_at_the_comments_own_spot(text):
    assert commands.parse("c", text).desc == commands.random_patch("c", text).desc


def test_a_place_never_makes_an_eraser_of_a_plain_message():
    assert commands.parse("c", "glider black 8,56").erase and commands.parse("c", "glider black 8,56").desc == "glider 8,56 se"
    assert not commands.parse("c", "8,56 black").erase  # no pattern named: it adds cells, as before


@pytest.mark.parametrize("text,kind", [("2", "multum"), ("I said 3!", "hook"), ("number 4 pink", "herschel"), ("#1", "eheptomino"),
                                       ("  2  ", "multum"), ("i think 2 wins", "multum"), ("3 🔥", "hook")])
def test_a_lone_pick_hatches_that_race_shape_at_the_comments_spot(text, kind):
    c = commands.parse("c", text)
    x, y = commands._spot("c", text, (life.H, life.W))[:2]
    assert c.kind == kind and c.desc == f"{kind} {x},{y}" and set(c.cells) == at(kind, x, y)
    assert len(c.cells) == 7 and not c.erase


@pytest.mark.parametrize("text", ["5", "0", "12", "2 or 3", "2 and 3", "2,3", "acorn 2", "glider 2", "random 2", "8, 56",
                                  "i think number 2 is going to win this one", "2 black", "in 2 hours"])
def test_anything_else_with_a_number_is_not_a_pick(text):
    c = commands.parse("c", text)
    assert c.kind not in commands.RACE_PICKS or text == "2 black"
    if text == "2 black":  # a pick, never an eraser
        assert c.kind == "multum" and not c.erase


def test_the_race_shapes_take_coordinates_like_the_other_patterns():
    for kind in commands.RACE_PICKS:
        c = commands.parse("c", f"{kind} 10,20")
        assert c.kind == kind and c.desc == f"{kind} 10,20" and set(c.cells) == at(kind, 10, 20)


def test_the_race_shapes_are_the_videos_seven_cell_shapes():
    rows = {"eheptomino": ".OOO|OO..|.OO.", "multum": "...OOO|..O..O|.O....|O.....", "hook": ".OO.|.O..|O...|OOO.",
            "herschel": "O..|OOO|O.O|..O"}
    for kind, s in rows.items():
        want = {(x, y) for y, r in enumerate(s.split("|")) for x, ch in enumerate(r) if ch == "O"}
        assert set(life.PATTERNS[kind]) == want and len(want) == 7


def test_square_is_another_word_for_block():
    c = commands.parse("c", "square 10,20")
    assert (c.kind, c.desc, set(c.cells)) == ("block", "block 10,20", at("block", 10, 20))
    blue = commands.parse("c7", "blue square")  # no place: a blue block at the comment's spot (as "blue block")
    x, y, _ = commands._spot("c7", "blue square", (life.H, life.W))
    assert (blue.kind, blue.color, blue.desc, set(blue.cells)) == ("block", "blue", f"block {x},{y}", at("block", x, y))
    lone = commands.parse("c9", "square")
    x, y, _ = commands._spot("c9", "square", (life.H, life.W))
    assert lone.desc == f"block {x},{y}" and lone.color is None
    assert commands.parse("c", "Square 10,20 blue").color == "blue"
    assert commands.parse("c", "square 10,20 black").erase  # erases as a block does
    assert commands.parse("c", "a blue square at 8, 56").desc == "block 8,56"


def test_everything_else_reads_as_before():
    assert commands.parse("c", "block 3,3").desc == "block 3,3"
    assert commands.parse("c", "glider 1,2 then square 5,5").kind == "glider"  # the earliest command still wins
    assert commands.parse("c", "squared 4,4").kind == "random"  # only the word itself
    assert commands.parse("c", "square 2").kind == "random"  # like "block 2": a pattern's name with a number


# ------------------------------------------------------------- places written other ways (Dec 12: "45x35 blue")
FORMS = ["45x35", "45X35", "45×35", "45 35", "45  35", "(45,35)", "(45, 35)", "45, 35", "45;35", "( 45 35 )"]


@pytest.mark.parametrize("form", FORMS)
def test_a_place_on_its_own_in_any_form_is_a_random_patch_there(form):
    c = commands.parse("c4", form)
    assert c.desc == "random 5x5 at 45,35" and c.cells == commands.random_patch("c4", form, at=(45, 35)).cells
    assert c.color is None and not c.erase


@pytest.mark.parametrize("form", FORMS)
def test_a_pattern_takes_any_form_of_place(form):
    assert commands.parse("c", f"glider {form}").desc == "glider 45,35 se"
    assert commands.parse("c", f"acorn {form} red").desc == "acorn 45,35"
    assert commands.parse("c", f"acorn {form} red").color == "red"
    assert commands.parse("c", f"block at {form}").desc == "block 45,35"
    assert commands.parse("c", f"random {form}").desc == "random 5x5 at 45,35"


def test_with_at_and_a_direction():
    assert commands.parse("c", "block at 45 35").desc == "block 45,35"
    assert commands.parse("c", "glider at 45;35 ne").desc == "glider 45,35 ne"
    assert commands.parse("c", "acorn (10, 20) red").desc == "acorn 10,20"
    assert commands.parse("c", "random at 45 35").desc == "random 5x5 at 45,35"
    assert commands.parse("c", "a blue square at 45x35").desc == "block 45,35"


@pytest.mark.parametrize("text, desc, color", [
    ("45x35 blue", "random 5x5 at 45,35", "blue"), ("blue 45,35", "random 5x5 at 45,35", "blue"),
    ("(12,7)", "random 5x5 at 12,7", None), ("12 7 pink", "random 5x5 at 12,7", "pink"),
    ("Blue 45;35!", "random 5x5 at 45,35", "blue"), ("45×35 🔵 cyan", "random 5x5 at 45,35", "cyan"),
    ("45x35 glider", "glider 45,35 se", None), ("12 7 blue square", "block 12,7", "blue"),
    ("45x35 blue in 10 min", "random 5x5 at 45,35", "blue")])
def test_a_place_and_colors_only(text, desc, color):
    c = commands.parse("c", text)
    assert (c.desc, c.color) == (desc, color)
    if desc.startswith("random"):  # the same patch "random 5x5 at 45,35" would make: this comment's bits, there
        x, y = map(int, desc.rsplit(" ", 1)[1].split(","))
        assert c.cells == commands.random_patch("c", text, at=(x, y)).cells


@pytest.mark.parametrize("text", [
    "I was born in 1990 and I'm 3 4 years old lol", "2026!", "top 10 50 cent songs", "hello 45 35",
    "45 35 60", "meet me at 10 20 tomorrow", "my top 3 4ever", "12 7 8", "1x1x1", "45x35x2 blue", "200x300",
    "45 35 blue is my favourite"])
def test_numbers_in_a_sentence_stay_a_plain_message(text):
    c = commands.parse("c8", text)  # exactly as before: its random patch at its own spot
    plain = commands.random_patch("c8", text)
    assert (c.desc, c.cells) == (plain.desc, plain.cells)


def test_single_numbers_and_sizes_are_as_before():
    assert commands.parse("c", "3").kind == commands.RACE_PICKS[2]  # a race pick
    assert commands.parse("c", "number 4 pink").kind == commands.RACE_PICKS[3]
    assert commands.parse("c9", "random 5x5").desc == commands.random_patch("c9", "random 5x5").desc  # a size, no spot
    assert commands.parse("c", "random 5x5 at 46,56").desc == "random 5x5 at 46,56"
    assert commands.parse("c", "glider 128x10").kind == "random"  # off the board: not a place, as "glider 128,10"
    assert cells("glider 127 71") == cells("glider 127,71") == at("glider_se", 127, 71)  # wraps as before


def test_chatter_is_words_with_nothing_a_move_is_made_of():
    for t in ("thanks!", "Thank you so much", "cool 😀", "lol", ""):
        assert commands.chatter(t), t
    for t in ("glider pls", "45x35", "blue", "black", "square", "random", "I said 3!"):
        assert not commands.chatter(t), t


def test_shape_words_draw_their_shape_with_or_without_a_place():
    for name in commands.SHAPES:
        assert commands.parse("c1", f"{name} 40,20 cyan").desc == f"{name} 40,20"
        assert commands.parse("c1", f"make a {name.upper()}s please").kind == name
    assert commands.parse("c1", "How do I make a Snowflake?").kind == "snowflake"
    assert commands.parse("c1", "❤️ 30,30").desc == "heart 30,30"
    assert commands.parse("c1", "🎄").kind == "tree"
    assert commands.parse("c1", "heart 20,20 black").erase
    assert commands.parse("c1", "across the starry board").kind == "random"  # only the whole word


def test_a_place_written_with_x_and_y_is_that_place():
    assert commands.parse("c1", "Block x31, y48 Pink").desc == "block 31,48"
    assert commands.parse("c1", "Acorn x10, y10 Orange").desc == "acorn 10,10"
    assert commands.parse("c1", "glider x=5 y=7 ne").desc == "glider 5,7 ne"
    assert commands.parse("c1", "heart X: 40 Y: 20").desc == "heart 40,20"
    assert commands.parse("c1", "x31, y48 pink").cells[0] == (31, 48) or commands.parse("c1", "x31, y48 pink").desc.endswith("31,48")
