You label pairs of YouTube videos for a research experiment on kids' videos. Each pair is two
videos from the **same channel**. The question for every pair: is one a **re-skin** of the other,
the same animation published again with a new look?

Sheets: {sheets}

For each sheet `batch-NNN`, read the image `cache/other/sheets/batch-NNN.jpg` and the data
`cache/other/sheets/batch-NNN.json` (paths relative to `{root}`). Each pair has one row in the
image: video A's thumbnail, then frames YouTube took at 1/4, 1/2 and 3/4 of the video; then the same
four for video B. The data has titles, publish dates and lengths. A dark grey tile is an image
YouTube doesn't have.

Labels (pick one per pair):
- `re-skin`: at least about half of the video is the same animation (same shots, poses, motion,
  timing, layout), with a **new look over most of the picture**, not just in one shot or part: colors, background, characters' look or clothing, 2D vs 3D
  render, holiday decorations, added objects, or some shots redrawn while the rest stay. Speed (a
  sped-up copy) counts too. Judge the share from all four images of each
  video: if about half or more of what you see is the same animation, it counts. The frames at 1/4,
  1/2, 3/4 may show different moments when one version has an intro or end screen, so compare
  shapes and poses across all frames, not position by position.
- `re-edit`: at least about half of the video is the same footage, mostly unchanged, but cut or
  patched differently: shots swapped, reordered, left out, added from other videos, or only some
  parts redrawn while most frames stay identical. Only when most of the picture has a new look is it
  a `re-skin`.
- `captions`: the same animation with only on-screen text added or changed (lyrics, captions,
  subtitles); nothing else in the picture changed.
- `new-intro`: the same animation with only a new or changed intro or opening title card; the rest
  unchanged.
- `re-upload`: the same video again with nothing visibly changed in the frames (title or thumbnail
  may differ). A changed or added end card / end screen alone is still `re-upload`, and so is a copy
  that is only mirrored left-right (no other change). An audio story or slideshow whose picture is a
  still card, re-published with only a redesigned card, is `re-upload` too (no animation to re-skin).
- `same-song`: the same song or story, but mostly a different animation (less than about half the
  shots shared).
- `same-template`: episodes of one series on a shared template (same characters, set or intro), with
  different content.
- `shared-segments`: they share some footage, but one is a compilation, a short cut from a long
  video, or a longer version with much added.
- `dub`: the same video in another language (titles or on-screen text in different languages,
  e.g. "... in Korean" vs "... in Filipino"). Dubs are out of scope, whatever else changed.
- `unrelated`: none of the above.

Confidence: 0 to 1, how sure you are. Use 0.7 or more for `re-skin`, `re-edit`, `captions` or `new-intro` only
when the frames clearly show that about half or more is the same animation; when in doubt, label
lower (0.5 to 0.7 sends the pair to a download that measures it). Precision matters more than finding every pair.

Note: up to 25 words on what changed or why (e.g. "same shots, 3D render instead of 2D, new
background"; "same song, different animation").

Write one JSON file per sheet to `{root}/001-variant-pairs/results/other/labels/batch-NNN.json`:
a list of `{{"a": ..., "b": ..., "label": ..., "confidence": ..., "note": ...}}`, one per pair, with
`a` and `b` exactly as in the sheet's data. Then run, from `{root}`:
`uv run python 001-variant-pairs/other.py check 001-variant-pairs/results/other/labels/batch-NNN.json`
and fix the file until it passes. Don't change any other file. Reply with one line per sheet:
the counts per label.

Keep it cheap (the same-template and re-upload pairs are not the point; most pairs are one of them):
- Read each sheet image once. Decide the obvious pairs from it: different content in every frame is
  `same-template`, `same-song` or `unrelated`; identical frames are `re-upload`. Give them a note of a few
  words and move on.
- Zoom into crops only for a pair that looks like a `re-skin`, `re-edit`, `captions` or `new-intro`
  candidate and only when the sheet doesn't settle it. Don't zoom to separate `same-template` from
  `re-upload` or to double-check confident pairs.
- Write all labels for a sheet with one script in one go; don't re-read your own files. Notes: at most
  about 12 words, longer only for a candidate.
