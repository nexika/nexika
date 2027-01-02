# bayan: do people find the answers clearer?

bayan's first test (#461). The question is whether people who didn't build Nexika find Claude's
answers clearer with bayan than without it.

## The pass line

From #391, decided on 8 Dec 2026: people prefer bayan's answer in at least 60% of at least 30
decided votes, and bayan's answers are flagged as wrong no more often than plain ones. "No
difference" votes are reported but don't count toward the 60%.

The report also shows the 95% Wilson interval. With 30 votes, 60% has an interval of about 42–75%.
That doesn't beat noise, which #391 defines as an interval that excludes 50%. To get past noise,
each pair needs at least 3 judges.

## How it works

1. **Prompts** (`prompts.tsv`): 20 real developer questions that other people wrote, 10 in English
   and 10 in Arabic (the Arabic ones are still to come), each with its link, license and author. Nexika's team didn't write them, and
   bayan wasn't tuned on them.
   How they were chosen is below, under "The prompts".
2. **Answers** (`bench.py gen`): Claude Code answers every prompt twice, in an empty folder with no
   tools (`--tools ""`), so neither arm can search or read files:
   - **plain**: no plugins.
   - **bayan**: only bayan, taken from a pinned commit (`git archive`), at reader level developer.

   Each run gets a fresh Claude Code config folder (`CLAUDE_CONFIG_DIR`) and fresh Nexika folders,
   so the user's own plugins, settings and bayan level never reach it. Only the login file is
   copied. A run counts only if it loaded exactly its arm's plugins. Claude Code's built-in plugins
   (`path: "builtin"`) load in both arms, so they are recorded but not compared. The runs share
   `~/nexika-bench/.paid.lock` with the other paid benchmarks, and they stop before any run that
   could take the total past `--budget`.
3. **Blind pairs** (`bench.py pairs`): for each prompt, a seeded draw decides which arm is answer
   x and which is y (`key.json`). The judging page also swaps left and right for each judge. The
   page's data has no arm names in it. `key.json` stays in `~/nexika-bench/bayan` until judging
   ends, because a judge who could read it wouldn't be blind.
4. **Judging** (`judge.html`): each judge picks the languages they read, then sees each pair and
   chooses "A is clearer", "About the same" or "B is clearer". They can flag an answer as wrong
   and add a note. Votes are saved in the page's store as one record per judge (`votes/<id>`),
   which only that judge and the page's owner can read. A judge whose browser can't reach the store
   gets a results code (`BAYAN1:…`) to send back.
5. **Score** (`bench.py score votes.json codes.txt`): the preference rate with its interval,
   overall and per language, the wrong-answer flags per arm, and whether the pass line is met.

## The prompts

Each prompt is taken by a fixed rule, not picked by hand, so nobody chose questions that suit bayan.
A prompt is the question's title, a blank line, then its body as plain text (code blocks kept).

**English (en01–en10).** Stack Overflow questions asked in 2024 (UTC), sorted by score, highest
first, as the Stack Exchange API returned them on 29 Dec 2026. The first 10 that pass three checks
are used. A question is skipped if it is closed, if its body has an image (the reader would need
to see it), or if its body is over 3000 characters of HTML. Three were skipped:

- [78163859](https://stackoverflow.com/q/78163859) (score 270): body 3868 characters.
- [78834898](https://stackoverflow.com/q/78834898) (score 192): an image in the question.
- [78970867](https://stackoverflow.com/q/78970867) (score 96): body 17549 characters.

Each post's license is the one the API reports for it, CC BY-SA 4.0 for all ten. The author is the
name shown on the post. Stack Overflow content needs attribution (link and author) and share-alike.

**Arabic (ar01–ar10).** Not chosen yet. There is no Arabic Stack Overflow, and the Arabic developer
Q&A sites checked either refuse automated reading (Hsoub Academy, Hsoub I/O) or have no clear
license for reuse (GitHub issues and discussions). Arabic Wikipedia's technical village pump has a
clear license (CC BY-SA 4.0), but almost all its questions are about running the wiki, not
questions a developer would ask an assistant. The maintainer adds ten by hand and writes here where
they came from and by what rule. Until then `gen` stops before any paid run.

## Run it

```bash
python3 benchmarks/bayan/bench.py gen --model sonnet --budget 2.5   # 40 runs, paid
python3 benchmarks/bayan/bench.py pairs                             # key, pairs, judge.html
# publish ~/nexika-bench/bayan/judge.html as a page with db + user, share it with the judges
python3 benchmarks/bayan/bench.py score votes.json codes.txt         # after judging
```

`votes.json` is a JSON list of the page's `votes/<id>` records. `codes.txt` holds one results code
per line.

## Who judges

Friends and colleagues who didn't build Nexika (#391). The maintainer doesn't judge, and no model
judges count toward the pass line.

## Limits

- Twenty prompts and one answer per arm. A single answer can be unusually good or bad, so the
  result describes these 20 pairs, not every answer bayan affects.
- Sonnet only, with no tools. In real sessions bayan also shapes commit messages, PR text and
  files, and this test doesn't cover those.
- Judges are people the maintainer knows. They are blind to which answer is which, but they aren't
  a random sample of readers.
- Judges see the question's source. That helps them understand the question, but it means they
  could look up an accepted answer.
