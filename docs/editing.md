# Editing with what you decoded: taste book and edit plan

Two commands turn the decode into instructions you can follow in **any** editor: Instagram Edits, CapCut, Premiere, DaVinci, or an agent that can drive one. Neither command edits video or opens your project. They write a checklist, an optional interactive review, or an edit plan. You or your editor make the edits.

| Piece | Needs | Cost |
|---|---|---|
| `taste` | `ffmpeg`, `yt-dlp` | free, runs on your machine |
| Whisper (speech to text) | `pip install 'reel-decode[transcribe]'` | free, open source, runs locally, no account or key. Optional for `taste` (it enables only the cuts-on-new-sentences rule); the decode uses it for transcripts |
| `edit-plan` | a `TYPESAFE_API_KEY` and your script as text (from Whisper, platform captions, or typed by hand) | a tiny charge per line |

## `reeldecode taste`: a taste book from edits you like

```bash
reeldecode taste URL1 URL2 URL3 --out tastebook.md --work taste-work
```

Give it 3 to 5 videos from a creator whose editing you want to copy (URLs or local files). For each one it downloads the video (`yt-dlp`), finds every cut (ffmpeg scene detection), saves a frame just before and just after each cut under `taste-work/frames/`, and, if Whisper is installed, transcribes with word timestamps. It then writes `tastebook.md`:

- **Measured in code, cited with timestamps:** average shot length, cuts per 10 seconds, cuts in the first 10 seconds, how long the opening shot holds, the longest shot, how many cuts land on the start of a new sentence, and words per minute (words over the full length; needs Whisper, otherwise it says "not measured").
- **Not measured:** zooms, captions, b-roll and sound effects. The saved frames are for you (or a vision model) to judge; add a rule only with a timestamp from a video to back it. The taste book says this out loud rather than inventing rules.

Cut detection is a threshold on frame change (`--scene`, default 0.3). Whip pans and flashes can read as cuts and soft dissolves can be missed; check a few timestamps by eye before trusting a rule. Split-screen and layered formats (a webcam over a board or cards) hide panel changes from a whole-frame threshold: a new card under a static webcam can score under 0.3. Try `--scene 0.15` there.

### Compare your own cut: `--ours`

```bash
reeldecode taste URL1 URL2 --ours my-render.mp4 --out tastebook.md --work taste-work
```

Your render is measured exactly like the references (same scene threshold, same transcript) and never enters the reference medians, so the rules stay the same with or without it. `tastebook.md` gains a section "Our cut against the references":

- **Pacing gaps.** One row each for average shot, opening hold, longest shot, cuts per 10 s and words per minute: the reference median, yours, and GAP when yours is more than 20% off (the longest shot is a ceiling, so only a longer one is a gap). A measure missing on either side (no cut detected, no transcript) is said, never counted as zero. The notes describe your cut ("ours cuts more often"); they are not instructions. When any video measures under 1 cut per 10 s, the section warns that the shot rows may be missing panel changes and asks for a lower `--scene` run.
- **Frames at matching beats.** `taste-work/beats-ours.jpg` puts the reference's frames on the top row and yours underneath, at 0, 1, 2 and 3 s by the clock and then at 25%, 50%, 75% and 95% of each video's own length. With several references, the one closest to yours in length is tiled and named. The beat times are listed beside the sheet.

The same rows print to the terminal; `taste-work/ours-stats.json` keeps the numbers.

### Review two local cuts together

```bash
reeldecode taste reference.mp4 --ours draft.mp4 --review review.html
```

Open the HTML in a browser. It embeds **both original files**, including any metadata. Keep it private. Use a new output filename each time. This mode replaces the Markdown run, skips configuration and transcription, and never downloads media. Use short H.264 MP4 files with AAC audio or no audio. Both ffmpeg and ffprobe must be installed. Embedding increases the combined file size by about a third.

- **Same time** holds the shorter cut on its last frame. **Same progress** compares equal percentages. The selected audio plays at normal speed while the other picture follows.
- Choose a beat or scrub the timeline. Pick which source sets the frame steps and cut list. Use the arrow keys outside form controls to step, or enlarge either picture. The scene threshold is the same as for the taste book. For subtle transitions, try `--scene 0.15`. Check the detected cuts visually.
- Pause, pick an action and type an instruction. Each note stays anchored to the beat where you started typing. Select a saved note to jump back and revise it.
- **Export notes** before closing. Saved notes stay in the current tab where browser storage permits. **Load JSON** accepts only the same pair of original files in the same order.

For an editing handoff, send the notes JSON separately. It contains file names, SHA-256 digests and edit decisions without video data. Match both digests before applying a note. Each entry includes `reference_seconds`, `ours_seconds`, one-based `reference_frame` and `ours_frame`, the action and your text. Work from `ours_seconds` when editing your cut. The tool never makes the edit.

### Comparing a trimmed take

If the draft starts 2.05 seconds later in the same recording, match the first spoken word before comparing captions or cuts.

```bash
reeldecode taste reference.mp4 --ours draft.mp4 --review aligned.html --ref-in 2.05
reeldecode taste reference.mp4 --ours draft.mp4 --review matched.html --auto-align
reeldecode taste reference.mp4 --ours draft.mp4 --review handoff.html --notes saved.json
```

- Give either or both starts in seconds with `--ref-in` and `--ours-in`. An omitted start defaults to zero. In any review, choose **Match in-points**, enter each start and press **Align**. Playback, beat jumps and the scrubber cover the shared interval. Frame labels use the original presentation timestamps.
- **Auto-align** needs NumPy. It looks for one clear offset in the local audio and stops if the match is weak or ambiguous. Listen at several points. A single offset cannot follow a later deletion or a speed change. Set new in-points for each section as needed.
- **Export notes** saves each aligned note with its own `in_points` pair (reference first) and `position` in seconds from that shared start. Click a note to restore the pair. The exported file also records the current pair when alignment is active.
- **Preload** with `--notes` to embed a saved JSON in a fresh private review. Original clock and percentage notes still work. File names, sizes, durations, hashes, beats, times and frame numbers must match. These checks cannot authenticate who wrote the notes. The HTML includes both videos and the note text.

### Listening to the changes

After `--auto-align`, open **Sound** to hear any opening or ending that falls outside the shared section. These times use the original file’s clock. Choose **Match again** to return to the paired pictures.

Within the overlap, choose **Hear both** to hear the reference followed by your cut at normal speed. Playback returns to the marked spot. You can also check either source separately. On the captions list, the same control plays the lines around a possible wording change.

The player compares the aligned mono audio in 40 ms windows. It marks sustained drops of at least 20 dB and strong differences in the waveform over at least two windows. The timestamps are listening cues. Short consonants, quiet speech and changes to one stereo channel can escape detection. Music, a timing shift or a deliberate trim can also trigger a cue. Always listen to the full export.

### Checking burned-in captions

When two cuts use the same speech, you can check light English captions against each other. Use the top and bottom of the caption area as whole percentages down the screen. For example, if the text appears halfway down the picture, try this command.

```bash
reeldecode taste original.mp4 --ours edit.mp4 --auto-align --caption-band 45:65 --review captions.html
```

For matching clocks, replace `--auto-align` with `--ref-in 0`. You can also supply manual in-points or use a `--notes` file containing the shared start times.

Open **Captions**. Select a wording change to jump to the two pictures. **Hear reference** and **Hear our cut** each play about two seconds around that moment and return to the still frame. If the words appear at different times, **Other moment** jumps to the second reading. Leave an edit note only after checking the pictures and audio. Selecting a saved note on a phone takes you back to both pictures with the note alongside them.

This option uses local FFmpeg and Tesseract with English data. It reads bright text four times per second in the overlapping region and looks for repeated readings. It compares words across line breaks and can miss punctuation, spacing, short captions, dark text, or words hidden by a busy picture. Graphics may be read as speech. Missing or different words are prompts to check, never an automatic correction or publication decision. No images or audio leave the machine.

### Using the taste book

By hand, in any editor: treat it as a checklist ("cut about every 2.9 s", "no shot over 8 s") and check your timeline against it.

With an agent that can drive your editor, paste this, with your own folder:

> Read `tastebook.md`. Cut my raw footage in `<folder>` following it exactly, using the editing tool you have. Keep a list of every rule you could not follow and why, and render the result as a new version next to the original.

## `reeldecode edit-plan`: keep, delete or move each line

```bash
reeldecode edit-plan script.txt --out edit-plan      # script.txt: one spoken line per row
```

Each line goes to Jev with the whole script around it. Jev answers three closed questions: a **verdict** (`keep`, `delete`, `move`), **where** a moved line should go (`opening`, `after_hook`, `before_payoff`, `end`) and a coded **reason** (`does_its_job`, `repeats`, `off_topic`, `weak`, `buries_the_point`, `answers_too_early`). There is no free-text reason, so nothing is parsed.

Output: `edit-plan.json` and `edit-plan.md` (the table, a "check by hand" list, and the new line order). Two corrections run in code because judging lines one at a time gets them wrong:

- A line said word for word more than once is judged "repeats" every time, so every copy would be deleted. The first copy is restored.
- A line kept for a reason that says it should go (`repeats`, `off_topic`, `weak`) is flagged for you instead of applied silently.

It is all or nothing: if any line gets no answer, no plan is written. Needs `TYPESAFE_API_KEY`.

### Using the plan

By hand: delete the `delete` lines, move the `move` lines where `where` says, and leave the rest. `edit-plan.md` shows the new line order.

With an agent that can drive your editor:

> Apply every verdict in `edit-plan.json` to my timeline using the editing tool you have: delete the `delete` lines, move the `move` lines where `where` says, leave the rest. Keep a list of what changed. Render it as a new version so I can compare it with the original. Do not apply a line flagged "check by hand" without asking.

Then run the new version through `reeldecode gate check` and the trial-version loop in [test-and-learn.md](test-and-learn.md): rendering several versions and letting the numbers pick is the cheap answer to "do I trust this edit".
