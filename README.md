# still-life

### A YouTube video that dies when its universe gets stuck in a loop.

**[▶ The video](https://www.youtube.com/watch?v=oFWeLMe4bhI)** · **[Watch it live](https://davidackerman.github.io/still-life/)** · [The Short](https://youtube.com/shorts/m-JcepjW41U) · [How it lives and dies](#how-it-lives-and-dies)

<p align="center"><img src="docs/acorn.gif" width="640" alt="An acorn, seven living cells, exploding into a whole universe of Conway's Game of Life as a zen garden: round stones spreading across raked sand while cherry petals drift by"></p>

**Every comment changes this universe. Some save it. Some kill it.**

- 🧬 **A real Game of Life**, running around the clock: 128×72 cells on a torus, one generation every 2 minutes, from a 7-cell acorn.
- 💬 **Every comment adds cells.** `glider 40,20 ne`, `acorn 64,30 red`, or just say anything, and add a color if you like. Replies count, and so do comments on the Shorts and messages in the live chat.
- 🪷 **A zen garden.** The live stream and the live page draw the universe as pale raked sand with a round river stone in every living cell (jade, rose quartz, red jasper or speckled granite, or a soft tint of the color its comment gave it), the rake lines circling every stone and a few cherry petals drifting by, over a soft, continuous handpan tune whose variations the board itself keeps reseeding (stones tok as they're born, and a temple bell rings where a comment lands).
- ⏳ **The video updates itself.** Its title counts down to its own death ("dies in 8d 21h 30m if nobody comments") and its thumbnail is the universe.
- 🔁 **Left alone, it always gets stuck.** A finite universe must eventually repeat a state, and then it loops forever. That starts a 24-hour countdown.
- ⚫ **If nobody breaks the loop, it dies.** An obituary video replays its life, the video goes private, and a bigger universe is born on the obituary.
- 🔍 **Nothing to trust.** Every run is in a hash-chained public log; anyone can replay the whole life from the seed and check it.

No server: a Python bot on GitHub Actions wakes every minute while people are commenting (every 2–3 minutes when it's quiet), steps the universe, reads the live chat (and every ~5 minutes the comments) and rewrites the video. The [live page](https://davidackerman.github.io/still-life/) computes the same universe in your browser, forecasts when it gets stuck, and rewinds through its whole life (`?gen=1234` links to a moment). Its full-screen button fills the screen with the board, wrapping around its edges as the universe does (`?full` opens it that way).

**Status:** live since November 8, 2026. The death sequence is built and rehearsed, and runs in dry-run mode for now.

## How to play

Comment on [the video](https://www.youtube.com/watch?v=oFWeLMe4bhI) or any of its Shorts, reply to any comment there, or type in [the live stream's chat](https://www.youtube.com/channel/UCh9o5dGhiczNcq29QsRZ6pg/live). The first command in your message wins:

| Comment | Adds |
|---|---|
| `glider x,y [ne\|nw\|se\|sw]` | a glider heading that way (default `se`) |
| `block x,y` · `blinker x,y` · `rpent x,y` · `acorn x,y` | that pattern, its top-left corner at (x, y) |
| `cells x,y x,y …` | up to 25 single cells |
| a pattern's name on its own: `block`, `glider ne`, `acorn` | that pattern, at a spot picked from your comment |
| anything else | a 5×5 random patch made from your comment |
| `random x,y` | that same random patch, its top-left corner at (x, y) |
| `help`, or just "what should I type?" / "best move?" | no cells: the bot answers with a move it just tested to give the universe the most time (a reply under your comment, or a message in the live chat) |
| add `red`, `orange`, `yellow`, `blue`, `purple`, `pink` or `cyan` | your cells in that color, on the live stream and in the Shorts |
| add `black` to a pattern: `glider 40,20 black`, `block black` | erases instead: the living cells under that shape die (only dead, so life can grow back into them). The five patterns erase, and so does `random` (`random 40,20 black`: its patch's live cells), one per person every 2 minutes (more wait their turn); a comment that names neither never erases |
| add a time: `rpent 40,30 in 1h`, `hi in 30 min` | the move lands that much later (up to a day ahead, 10 scheduled per person); the stream shows what's coming up |

`x` is 0–127 and `y` is 0–71, from the top-left; patterns wrap around the edges. Comment as often as you like: up to 3 moves per person land each generation (every 2 minutes), the next 9 wait their turn over the following few minutes, and the rest are skipped. The bot checks every few minutes and lands each move at the generation you posted it. Cells are only ever added, except by `black`, and deleting a comment doesn't undo it.

A color is only paint: the game plays out exactly the same with or without it. Painted cells keep their color as they move, and a newborn cell takes the color most of its three parents have, so a colored glider stays colored as it flies.

## What's new

Each change is also flagged ✨ on the [live page](https://davidackerman.github.io/still-life/)'s timeline and announced as the stream's rewind passes it (the list: [`docs/changes.json`](docs/changes.json)). Times are New York time.

- **Sun Nov 8, 7:15 PM:** every comment counts (no more one move per person per hour)
- **Tue Nov 10, 11:42 AM:** live-chat messages became moves
- **Tue Nov 10, 7:35 PM:** top savers and killers in the pinned comments
- **Wed Nov 11, 2:57 PM:** colors: add a color word to paint your cells
- **Wed Nov 11, 8:29 PM:** up to 3 moves per person per generation; a pattern's name alone lands it
- **Thu Nov 12, 11:16 AM:** tails: cells fade out as they die
- **Thu Nov 12, 1:31 PM:** extra moves wait their turn instead of being skipped
- **Thu Nov 12, 3:06 PM:** schedule a move: add a time, like `rpent 40,30 in 1h`
- **Mon Nov 16, 11:29 AM:** the future: at :15 and :45 the stream plays how it dies if nobody comments
- **Mon Nov 16, 3:26 PM:** black erases: `glider 40,20 black` kills the living cells under that shape (one eraser per person every 2 minutes)
- **Tue Dec 15, 6:20 PM:** the move lab: the [live page](https://davidackerman.github.io/still-life/) tests a move before you post it (what it does to the time left), or finds a hero move and a villain move for you
- **Tue Dec 15:** ask for a move: comment `help` (or "what should I type?") and the bot answers with a move it just tested; asking lands no cells

## How it lives and dies

One generation every 2 minutes, around the clock.

- **ALIVE**: evolving. The title counts down to when it would get stuck if nobody commented.
- **Stuck in a loop**: it has repeated a state, which a finite universe left alone always eventually does. A 24-hour countdown starts.
- **A comment broke the loop**: it can't die until the deadline. Still changing then? It lives. Back in a loop? It dies (a *new* loop restarts the 24 hours).
- **DIED**: an obituary video replays its life, this video and its Shorts go private, and a bigger universe is born on the obituary.

## Nothing to trust

Every run is in a hash-chained public log ([`state/log.jsonl`](state/log.jsonl)); `python replay.py` rebuilds the whole life from the seed and checks it. The log holds game data only: comment text, IDs and channels are never stored ([privacy](https://davidackerman.github.io/still-life/privacy.html)).

## Running it

Setup, the bot's moving parts and the file map: [SETUP.md](SETUP.md).
