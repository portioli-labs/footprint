"""The tokens of one ordinary chat, estimated from its steps and its length.

For chats that leave no token log and show no counter. Every step re-reads all that came before it,
so the tokens grow with steps times length, plus what is loaded before the first word."""

# Low, central and high. From a handful of measured chats, so the ranges are wide.
CHARS_PER_TOKEN = {"low": 3.5, "central": 2.8, "high": 2.2}
OUTPUT_SHARE = {"low": 0.15, "central": 0.25, "high": 0.4}  # of the chat's text, the part Claude wrote
START = {  # instructions, skills and tool descriptions, there from the first step
    "plain": {"low": 10_000, "central": 25_000, "high": 80_000},
    "project": {"low": 25_000, "central": 70_000, "high": 150_000},
    "tools": {"low": 130_000, "central": 180_000, "high": 240_000},  # chosen on 4 measured chats, tried on 6 others
}
# The part of START that the first step writes to the cache. The rest is there already, kept from other chats, and is
# read: measured chats with many tools wrote about 15 to 25% of it. High is a cold start. The other kinds are not measured.
FIRST_WRITE = {"tools": {"low": 0.15, "central": 0.2, "high": 1}}
LONG = 100  # from about this many steps they are easy to undercount by eye (110 for 189 in one measured chat), and the
# chat reloads its cache or is summarised, which its length does not show. So the high end doubles the steps.


MOST_READ, MOST_WRITTEN = 1_000_000, 128_000  # tokens in one step: the largest context window and answer


def possible(tokens, steps):
    """Whether a chat of that many steps can hold these counts, to catch a slip of a digit or a mixed-up order."""
    read = sum(tokens.values()) - tokens["output"]
    return read > 0 and read <= steps * MOST_READ and tokens["output"] <= steps * MOST_WRITTEN


def estimate(kind, steps, chars):
    """{band: {token_type: count}}"""
    out = {}
    for band, start in START[kind].items():
        text = chars / CHARS_PER_TOKEN[band]
        n = steps * 2 if band == "high" and steps >= LONG else steps
        written = start * FIRST_WRITE.get(kind, {}).get(band, 1)
        out[band] = {"input": 0, "output": round(text * OUTPUT_SHARE[band]), "cache_write": round(written + text),
                     "cache_read": round(start - written + (n - 1) * (start + text / 2))}
    return out


def start_from_growth(read, written, steps, band="central"):
    """Tokens read in the first step, if all that was written to the cache is growth or part of the start."""
    average, part = read / steps, FIRST_WRITE["tools"][band]
    grown = max(0, written - part * average) / (1 - part / 2) if steps > 1 else 0
    return max(0, average - grown / 2)


def sizes(kind, read, written, steps, summarized=False):
    """{band: (tokens read in the first step, tokens read in the latest one)} of a chat of which only the totals are known.
    A chat grows, so the average step lies between the two; taken as halfway. What it grew by was written to the cache, less
    the part of the start that the first step wrote. In a long chat the cache also expires and is written again, which looks
    like growth: so the first step is never put below the usual start of this kind of chat. After a summary the counts tell
    nothing of the start, only the usual one is left."""
    average, out = read / steps, {}
    for band, usual in START[kind].items():
        first = min(average, usual if summarized else max(usual, start_from_growth(read, written, steps, band)))
        out[band] = round(first), min(MOST_READ, round(2 * average - first))
    return out


FEW = 10  # steps below which a new chat rarely pays yet. Chosen on half of 86 real Claude Code sessions, tried on the others.
LIGHTER = 1.05  # a new chat is lighter only when this one has grown by more than a twentieth
# What a new chat costs before its first answer: the part of its start that it writes to the cache (see FIRST_WRITE; here
# for every kind of chat, as the range has to hold a cold start anyway) and a summary of this chat to carry over, in
# tokens. The summary sizes are assumed, from half a page of notes to several pages.
MOVE = {"best": (FIRST_WRITE["tools"]["low"], 1_000), "central": (FIRST_WRITE["tools"]["central"], 2_000), "worst": (1, 5_000)}


def avoided(first, latest, steps, case="central"):
    """Tokens that a new chat saves over that many steps, against going on here; negative where it needs more.
    One more step here writes the summary. The new chat writes it to the cache with part of its start, and then
    re-reads both at every step. What both would do alike is left out: the new answers, and the text still to come."""
    written, summary = MOVE[case]
    return {"input": 0, "output": -summary, "cache_write": -(written * first + summary),
            "cache_read": steps * (latest - first - summary) + written * first + summary - latest}


def pays_after(first, latest, factors, case="central"):
    """How many steps a new chat needs to make up for the move, or None if it would be about as heavy as this one."""
    if latest - MOVE[case][1] < first * LIGHTER:
        return None
    per = factors["energy_wh_per_mtok"]
    move, one = (sum(n * per[t]["central"] for t, n in avoided(first, latest, steps, case).items()) for steps in (0, 1))
    return -move / (one - move)


KNOWN = {"low": 0.9, "central": 1, "high": 1.1}  # new chats of one person do not all start alike: about a tenth either way


def sizes_from(start, read, steps):
    """Like sizes, for a person who knows what their new chats start with."""
    average = read / steps
    first = {band: min(average, start * part) for band, part in KNOWN.items()}
    return {band: (round(x), min(MOST_READ, round(2 * average - x))) for band, x in first.items()}


def clear_from(start, sizes, read, steps, factors, incomplete=False):
    """Whether a known start settles it: the same answer over its whole range, and an average that can come from it."""
    pays = [pays_after(*size, factors) for size in sizes.values()]
    return not incomplete and read / steps >= start * KNOWN["low"] and len({x is not None and x <= steps for x in pays}) == 1


def clear(sizes, read, written, steps, factors, incomplete=False):
    """Whether the totals of a measured chat are enough to say 'go on here' or 'start a new chat'. Two chats can have the
    same totals: one that grew, and one with a heavier start that loaded its cache again after a break."""
    def move(first, latest):
        pays = pays_after(first, latest, factors)
        return pays is not None and pays <= steps
    average = read / steps
    if steps > 1 and (incomplete or written > average):  # more written than a whole step reads: a break, or it grew a lot
        if move(*sizes["central"]):
            return all(move(*size) for size in sizes.values())
        if pays_after(*sizes["central"], factors) is None:
            return False
    # Told to stay only because the start was taken as the usual one, while the cache says that the chat grew.
    first = start_from_growth(read, written, steps)
    return move(*sizes["central"]) or not move(first, 2 * average - first)
