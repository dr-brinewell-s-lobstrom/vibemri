# VibeMRI

![VibeMRI: Visualize the Journey of Code.](web/logo.jpg)

Replays a project's history as a scan of its code. Every file is a small box of its real lines, placed inside its folder. Prompts go in on the left, the documents they bring in light up, and the code that changed afterwards lights up next. It covers the project from its first commit, and shows Claude Code's work live once a folder is wired.

## Example video

[![VibeMRI scanning itself: a prompt on the left, with curves running to the files it changed](examples/vibemri-16x.jpg)](examples/vibemri-16x.mp4)

VibeMRI scanning its own history, with the real prompts that built it. Click the picture to watch: 12 seconds at 16x speed, made with the *Render MP4* button in Private, *Activity* view. Every step has a frame of its own, so pause it and step through to read along. Most of the early commits were reconstructed afterwards from the session that built it.

## Getting started

You need [Git](https://git-scm.com) and [Python](https://www.python.org) 3.9 or later. There is nothing to install.

```bash
python make_sample.py            # optional: builds a fictional project to try, sample/runabout
python serve.py                  # opens http://127.0.0.1:2001/ in your browser
```

Use `python3` on macOS and Linux. Any project you have cloned in full will open; a ZIP download or a shallow clone lacks the history. Prompts appear if you use Claude Code on this machine.

With bash, `vibemri.sh` does the same and more:

```bash
./vibemri.sh                      # viewer on http://127.0.0.1:2001/, folder picker
./vibemri.sh path/to/project             # straight to a project; --port N, --no-open, --share
./vibemri.sh wire path/to/project        # record Claude Code sessions STARTED IN that folder
./vibemri.sh unwire path/to/project
./vibemri.sh sample               # rebuild the fictional sample, sample/runabout
```

A folder opens as one map of every git repository in and under it, merged by time. Repositories with over 2,000 commits start unticked under *Repositories* (vendored projects would swamp the rest), and so does the fictional sample.

Keys: Space play/pause, Left/Right previous/next change, prompt or push, Up/Down speed, Home start, End live, F fit. Drag and wheel move the map. Click a file for its history; double-click it (or *Show in folder*) to open its folder with the file selected. The file itself is never opened, and this is off in Share; click a prompt to go to it.

Playback never skips. At any speed each prompt, edit, change and push has the screen for at least one frame at 60 fps (about 17 ms), so a 60 fps recording has a frame of every one; dense stretches at high speeds therefore run slower than the speed you chose. **max** is the fastest speed possible without skipping, calculated for each project: every step gets that one frame and no more, which is up to 60 steps a second. Only file reads can share a frame, and all of them are drawn.

**Render MP4** (lower right) makes a 1080p video of the whole history, start to finish, at the speed you choose and 60 frames per second. It tells you the length and waits for a go-ahead. Each video opens with the logo for two seconds. It draws every frame itself instead of filming the screen, so nothing is skipped however slow the machine is. It follows the current view: Private or Share, Activity or Total, and the ticked repositories. Videos go to `renders/`. It needs [ffmpeg](https://ffmpeg.org) on the PATH; nothing else does.

## Reading the map

| Sign | Meaning |
|---|---|
| Green / orange inside a file | the exact lines added / where lines were removed |
| Bright outline, ripple | changed, in the colour of whoever changed it |
| Thin outline | read |
| Cream box | a document (`.md`), in its true place in the tree |
| White curve | from the prompt to a document, or to code when no document came first |
| Cream curve | from a document to code changed after it |
| `×N` on a cursor | one commit touching N files |
| White flare, flag on the timeline | a push; the link to the published repository appears from the first one on |
| Total changes | shading by how often each file has changed so far; the area list adds up every change so far (in Activity, the last 20) |

**Curves show order, not proof.** A cream curve means "read or edited earlier under the same prompt" (the last three documents), not that the document caused the change.

Boxes grow with line count up to 500 lines, then with its square root, so vendored data files do not crowd out the work.

## Who gets the credit

- A commit that names Claude in `Co-Authored-By` is shown as that model; the side panel says whose name it was committed under. Git does not say who really typed a change, so older hand edits to `.md` files cannot be told apart.
- Live: the main thread is shown by model, a subagent by its task description.
- **Outside Claude** is anything that changed between turns: a hand edit, or another program. A hand edit made *while* Claude is working is credited to its next shell command.

## Where it comes from

| Source | Gives | File |
|---|---|---|
| git history (`log -p -U0`, first parent) | every change, reversible line by line | `gitcore.py` |
| git's log of pushes (`logs/refs/remotes`) | each push made from this machine; kept about 90 days by default | `gitcore.py` |
| `~/.claude/projects` session files | past prompts, reads, edits, subagent tasks | `sessions.py` |
| Claude Code hooks | the same, live, and kept | `record.py` |
| `serve.py` | merges them, streams them to the page | `web/` draws: `map.js` state and layout, `app.js` playback |

- **Past commits are tied to prompts** by finding the one session whose commit command was running at that second. No match, or two, means no link. A commit whose message has a `Session: <id>` line is linked by that instead.
- **Shell reads** (`cat`, `head`, `sed -n`, `grep` ...) are recognised from the command text: a cautious guess that misses some.
- **Recordings are git commits in a private object store** under `recordings/`, chained onto the project's own history. The project's `.git` is read, never written. A recording needs its project's repository to replay: if that is deleted, or its history rewritten and garbage-collected, the recording goes with it.
- Recordings are spliced into history where they happened. While one ran, its fine-grained edits replace the commits made in that time. Four idle hours close a recording.
- Not recorded: files git ignores (`.env` ...), untracked files over 5 MB, folders with no git repository.

**Private and Share** (switch in the header). The server does the hiding, so in Share the page never receives what is hidden.

| | Private | Share |
|---|---|---|
| Prompts | full text | numbered cards; the curves still run |
| Commit messages | all | only commits already pushed; others read "Unpublished change" |
| Names | commit authors, subagent tasks | authors of pushed commits; otherwise "Author 1", "Subagent 1" |
| Server addresses, `user@host` | shown | removed |
| Repositories never pushed | ticked | start unticked, if the folder has a published one |
| File and folder names, line shapes, dates | shown | **shown** |
| Keys, tokens, passwords | removed | removed |

`vibemri.sh <project> --share` starts a server that cannot be switched to Private. The folder picker shows local folder names in either mode.

**Secrets.** `redact.py` takes keys, tokens and passwords out before a prompt is stored, in both modes. Files that look like keys by name, or hold a private key or known token, are never recorded. This is pattern matching: a password written as an ordinary word gets through to Private.

**Your own words.** Put a name or anything else you want kept off the screen in `blank-words.txt`, one per line, next to `serve.py`; git ignores the file. Prompts, messages and names then show `[removed]` in its place, in both modes and in rendered videos. Reload the page after changing it. File and folder names are not touched.

**Privacy.** `recordings/` holds prompts and file contents. Keep it off the internet. The server listens on 127.0.0.1 only and refuses requests from other web pages. Nothing here sends anything anywhere.

If recording seems to stop, look in `recordings/errors.log`: the hook never interrupts Claude, so it reports there. Hooks load when a session starts; sessions already open are not recorded.

## Tests

```bash
python test/check_replay.py <repo>     # replays every change, compares with git, undoes it all
python test/hook_time.py <repo>        # recorder timing, throwaway store; checks .git is untouched
python test/list_events.py <folder> 20 # what the viewer is sent
node test/shot.mjs <url> <outdir> name='<js>'   # headless Edge screenshots
```

Run the recorder tests with `VIBEMRI_STORE` pointing at a scratch folder.

## Next

- 3D: only `layout()` and `draw()` in `web/map.js` would change; the events stay the same.

## License

[MIT](LICENSE)
