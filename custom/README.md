# Customizing Maeve

Everything in this folder is yours to edit. Changes apply on your next message; no restart needed
(except `context_size`, which applies the next time Maeve starts).

| File | What it does |
| --- | --- |
| `instructions.md` | Your instructions for Maeve in both profiles, like Claude's custom instructions. Empty by default. |
| `instructions-personal.md` / `instructions-professional.md` | Instructions for one profile only. |
| `skills/<name>/SKILL.md` | Skills: know-how Maeve loads when a task fits. Copy `skills/_example` to start one. Folders starting with `_` are ignored. An optional `keywords:` line (comma-separated) makes a skill load by itself when a task mentions one of them. |
| `settings.json` | Speed, memory and agent settings (below). |
| `schedules.json` | Scheduled jobs Maeve runs by herself (below). |

Text inside `<!-- -->` comments is ignored, so the templates add nothing until you write outside them.

## Chat commands

- `/agent <task>`: work on a task with tools (files, commands, web). Maeve also picks tools on her own when a message needs them, and the Coding workspace always has them.
- `/customize` (or the Customize button): edit instructions, skills and settings in the app.
- `/instructions` (or `/instructions profile`), `/settings`: open the files directly.
- `/undo`: reverse Maeve's most recent change to her own files. `/changes`: list recent saved changes.
- `/backup [name]`: back Maeve up now (memory and chats, settings, instructions, skills, projects and app code; no models or art) into `C:\MaeveAI\backups`. Asking her in words ("make a backup") works too. `/backups` lists them. `/restore [name or date]` rolls back to one (the newest if you leave it out) after saving a safety backup of right now; files that aren't in the backup are never deleted. Maeve Hub has the same under Settings, then Backups, and `Backup-Maeve.cmd` makes one with a double-click.
- `/skills`: list your skills.
- `/remember <text>`, `/memories`, `/forget <number>`: manage memories.

## Working on herself

Maeve's own code, settings, instructions and skills live in C:\MaeveAI. When she edits them, she saves a git checkpoint first and commits her change afterward, so `/undo` can reverse it. She can run `self_check` (compile everything and test-launch the app), restart herself after you approve, look at the screen or an image, and keep a task list in the chat for longer jobs.

## settings.json

- `keep_alive`: how long the chat model stays loaded after a reply (`"20m"`, `"1h"`, `"-1"` for always). Longer is faster but holds about 13 GB of VRAM; photos and videos unload it automatically.
- `prewarm`: load the model when a chat workspace opens, so the first reply is not a 15-second cold start.
- `context_size`: tokens Maeve can see at once. 32768 costs about 0.5 GB VRAM more than 8192 and about 3% speed.
- `history_turns`, `history_chars_per_message`, `memory_limit`: how much conversation and memory goes with each message.
- `auto_memory_mode`: `"always"` lets Maeve save a memory from any message; `"phrases"` only after phrases like "remember that" (the old behavior).
- `stream_replies`: show replies as they are written.
- `chat_summaries`: when you move on from a chat (start a new one, switch chats, or reopen the app), Maeve writes a one- or two-sentence dated note about it into her memories, so later chats know what you did. `chat_summary_limit` is how many of the newest summaries go with each message. Summaries show up in `/memories` and can be forgotten like any memory.
- `ollama_env`: settings for the Ollama runner that make her answer faster on this GPU without changing her model: `OLLAMA_FLASH_ATTENTION` on, and `LLAMA_ARG_FIT_TARGET` 512 (MB of GPU memory left free, so more of the model fits on the GPU). They apply when Maeve starts Ollama herself. If Ollama is already running on its own (the tray app), run `tools\set_ollama_speed.ps1` once so it uses them too (`-Remove` undoes it). If games or the 3D view stutter while she answers, raise 512 to 1024.
- `chat_options`: Ollama sampling options for chat and tools. Set to Qwen's recommendation for this model (`temperature` 0.7, `top_p` 0.8, `top_k` 20, `presence_penalty` 1.5) on 2026-12-05 for livelier writing. Maeve used `temperature` 0.5 alone before; put that back to return to the old style.
- `backups_to_keep`: how many backups to keep (default 20). The oldest are removed when a new one is made; only backup zips in `backups` are ever removed.

- `look_up_characters` (in maeve_config.py, on): before a picture that names a character or a real person ("Magik from Marvel Rivals", including `/image`), Maeve finds them on their franchise's Fandom wiki (or Wikipedia), reads the facts there (hair, eyes...), looks at their official picture, and adds a short description of their look to the prompt. When she's in the picture herself ("Maeve cosplaying as Magik"), only the costume is borrowed. Offline, or when nothing is found, the prompt is left as it was. Looks are remembered in `outputs\references\appearances.json` for 30 days (delete a line to make her look again).

Photos: Maeve sends a photo only when a message asks for one or hints at it (photo, selfie, show me, let me see, what are you wearing, another one…), or right after a photo when you ask for a variation (now at sunset, same but closer). The rule is `PHOTO_HINT` in maeve.py.
- `agent.mode`: `"auto"` (Maeve decides when to use tools), `"command"` (only `/agent`), or set `agent.enabled` to false.
- `agent.auto_approve`: tools that run without asking. Writing files, editing files and running commands ask first unless you add `write_file`, `edit_file` or `run_command` here.
- `agent.working_directory`: where relative paths and commands start.
- `agent.self_review`: before a bigger file change (at least `agent.self_review_min_lines` changed lines, 20 by default) reaches you for approval, Maeve checks it once herself and fixes what she finds first. The approval box says when she checked it. Set to false to skip the check.
- `agent.think`: set to true to let the model reason before acting (slower, sometimes better on hard tasks).
- `agent.web_access`: false turns off web search and page fetching. Maeve checks whether the PC is online first and works normally offline.
- Brave Search: put the API key in `C:\MaeveAI\data\brave-search-key.txt` (data\ is never saved in her change history; `agent.brave_search_key` works too but is saved). Brave gives $5 of credit a month (about 1,000 searches) and bills past it with no cap of its own, so Maeve stops using Brave after `agent.brave_monthly_limit` searches a month (900; counted in `data\brave-usage.json`, resets on the 1st) and falls back to DuckDuckGo, then Wikipedia.

## Art styles

Maeve can save an art style and use it for any picture, with her face (or yours) kept. Give her two or more example pictures and a name: "save a style called elegant Ink from the pictures in ~\Pictures\ink". She looks at them and writes the style's recipe (medium, lines, palette, lighting, finish) into `custom\styles\<name>.json`, which you can read and edit. Then say "in my elegant Ink style" in any picture request, `/image` included. `list_styles` shows them; `Harbor Print` is an example made from test pictures.

Quickest way: drop a folder of pictures onto the chat window. The message box fills in with a request to make a style named after the folder and train its LoRA (when it has 10 or more pictures); change the name if you like and press Enter, then approve the training.

For a steadier look, ask her to train the style's own LoRA (10 or more examples, 20 to 40 is better; about 15 to 30 minutes on the graphics card; she asks first). It is stacked on top of the character LoRA at `lora_strength` (0.8, in the style's file): lower it if faces drift, raise it if the style is too weak. Training copies go in `data\styles\<name>\`; your example pictures are never changed. Use pictures you made or have the right to use.

## Changing pictures you send

Drop or paste a picture and say what to change: "remove the cat from this photo", "make the mug red", "put a hat on the dog". Maeve finds it, redraws only that spot and leaves every other pixel exactly as it was, and checks that a removal worked; the new picture shows in the chat (your original isn't changed). "Redraw this in my Harbor Print style" redraws the whole picture in a saved style with the same contents; say "stronger" or "closer to the original" to change how far it goes. Restyles use Krea 2's depth control, so walls, furniture and people stay where they were. The settings are at the top of `maeve_edits.py`: DEPTH_STRENGTH (0.8; higher keeps the layout more exactly but takes less of the style), REMOVE_DENOISE, and SECOND_PASS and FLAT_COLOURS for when the depth files are missing.

## Scheduled jobs (schedules.json)

Jobs Maeve runs by herself at set times. Each result becomes a new chat in your chat list (titled with the job's name and date), with a copy in `outputs\schedules\<job>\`. You can also ask Maeve to add or change a job; she shows you exactly what it will do and you approve it.

- `time` (24-hour, like `"07:30"`), `days` (`"daily"`, `"weekdays"`, `"weekends"` or a list like `["mon", "thu"]`), `profile` (`professional` or `personal`), `task` (what to do, in your words), `enabled` (false pauses it).
- `allow`: tools the job may use with no one there to approve them. Reading, web search and looking at things are always allowed; writing files, editing files and running commands need to be listed here.
- Comes with `morning-briefing` (on, 07:30 daily) and `overnight-game-build` (paused).
- Jobs run while Maeve's chat window is open; one missed while it was closed runs when you next open it (within 6 hours). To run them while she is closed, run `tools\register_schedules.ps1` once (adds a Windows Task Scheduler task that checks every 15 minutes while you are signed in; `-Remove` takes it away).
- `python maeve_schedules.py list` shows the jobs; `python maeve_schedules.py run morning-briefing` runs one now.

## Projects

For anything bigger than one sitting (a game, an app), ask Maeve to start a project. Each project has a folder in `C:\MaeveAI\projects\<name>\` with `NOTES.md` (the goal, where things stand, decisions, next steps and a dated log) and a folder for its files, or it can point at an existing folder. Say "let's keep working on <project>" in any chat and she opens it: its notes come with every message in that chat and its folder becomes her default folder. When a chat with an open project ends, its summary is added to the project's log. You can read or edit `NOTES.md` yourself. Chest Hunt is already set up as a project.

Before a big game, Maeve writes a short design plan, `DESIGN.md` in the project's folder: the idea, how it plays, the levels, the art she'll make, and the build order in small playable steps, plus questions for you. She shows it to you and waits for your changes or your go-ahead before building. You can also edit the file yourself; she builds from what it says, and it goes with every message while the project is open.

## Watching you play

Say "watch me play" (with the game's name or .exe, or "in Unreal" for Play in the editor) and Maeve watches while you play-test: a screenshot of the game's window every 5 seconds and the game's own log. Her model steps off the graphics card while you play so the game runs smoothly. When you close the game (or stop Play, or press Stop), she goes over what she saw and tells you the bugs, most serious first; the report and screenshots are in `outputs\playtest\watch-<date>\`, and a note goes in the open project's log. She fixes things only after you agree. Watching a game that's already running needs no approval; starting one asks first.

## Handy shortcuts

- **Up arrow** in an empty message box brings back your last message to fix and resend. Press it again for older ones, Down to go forward.
- **Ctrl+F** searches all your chats in this profile. Click a result to open that chat with the words highlighted.
- **Drafts** are kept for each chat, even if you switch chats or close Maeve.
- **Notifications:** when something takes a while (a picture, a style LoRA, a game build) and Maeve is minimized or behind another window, Windows shows "Maeve finished" and her taskbar button flashes. Click the notification to bring her back. In the private profile it never shows what she said.
- **Right-click** in the chat to copy. Right-click one of her pictures to open it, copy it, show it in its folder, copy its path, edit it, or restyle it in one of your saved styles.

## More handy things

- **Try again** under her newest reply asks again for a fresh answer. **Right-click your last message → Edit and resend** to change it. The old version is set aside, not deleted.
- **Stop** (Cancel or Esc) keeps what she had written so far.
- **Right-click a chat** in the list to pin it to the top, rename it, or export it.
- **Gallery** (the button next to View, Ctrl+G, or the + menu) shows every picture she has made, filterable by chat or style. Maeve and Private Maeve each have their own.
- **Favorites and thumbs:** ☆, 👍 and 👎 under her replies, and favorites for pictures. Chat search and the gallery can filter to them.
- **Snippets:** save the message box from + → Snippets, then type //name to drop it in.
- **Drag out** a picture from the chat or gallery into another app. **Compare**: Ctrl+click two pictures in the gallery.
- **Length ▾** beside Send picks Short, Normal or Detailed answers.
- **Studio** (header button), all offline on this PC:
  - **Models:** describe something, drop a picture, or give front/left/back/right pictures, and it becomes a textured 3D model (Hunyuan3D 2). Tidy for games stands it on the ground at a real size; Repaint gives it a new texture in one of her art styles.
  - **Music & Sounds:** sound effects (three takes to choose from) and songs or instrumentals with optional lyrics.
  - **Animations:** pick a model and moves from your Mixamo packs; it gets a skeleton and each move as .glb and .fbx.
  - Everything is tagged and searchable, and Maeve can find and reuse it in your games. You can also just ask her in a chat.
- **Music** (header button): your music library in a Spotify-style window, with playlists, favorites, artists, albums and themes, Maeve's visualizer or the album cover while it plays, and free music from the Internet Archive. New albums with a person on the cover get a version with Maeve in it (shown in place of the originals in both profiles). You can ask Maeve to play something.
- **“Hey Maeve”:** Voice menu → Listen for “Hey Maeve” whenever Maeve is open.
- **Sync memories and skills** (+ menu) with the laptop through a shared folder. Only memories and skills travel, never her personality or settings.
- The window remembers its size, place, last chat and chat list, and the header shows whether her models are loaded.
- **Export a chat** (Ctrl+E) as Markdown, pictures included, or as a PDF.
- **Point at a message** to see when it was sent.
- **Shortcuts:** Ctrl+N new chat, Ctrl+Up / Ctrl+Down to move between chats, Esc to stop a reply, Ctrl+Shift+C to copy her last reply.
- The message box grows as you type, and counts words once a message gets long.

## Spell check

Misspelled words in the message box get a red underline (Windows' own spell checker, the same one Notepad and Edge use). Right-click one for suggestions; choosing one replaces the word. Add to dictionary teaches Windows the word for good; Ignore skips it until Maeve restarts. Right-click anywhere for Cut, Copy, Paste, Select all, Undo and Redo. Paths, /commands, links and code aren't checked.

## Pictures

Drop a picture onto the chat, or copy one (a Win+Shift+S screenshot, an image from a page) and press Ctrl+V in the message box, then type what you want: "what's this error?", "make this button look like this", "write down the score". Maeve sees the picture herself, with her chat model, and can act on it with her tools. Pasted pictures are saved in `outputs\pasted\`.

## Game templates

`tools\new_game.ps1` starts a game that is playable from the first build: `-Engine unity` (a third-person starter with pickups, hazards, score, timer, win and lose, restart, and Blender model support) or `-Engine unreal` (Unreal's own ThirdPerson, FirstPerson or TopDown template with its content). Maeve uses it for new games; the details are in `skills/game-making`.

## Unreal editor, live

Maeve can open an Unreal project in the editor and work in it while you watch: import her Blender models, place and move things, change the lighting and settings, and press Play to check the level. It uses Unreal's own Python remote execution, which only listens on this PC (no cloud service, no open port to the network). Opening a project with her turns on, in that project only, the Python Editor Script Plugin, Editor Scripting Utilities and "Enable Remote Execution". Her helper commands are in `tools\unreal_helpers\maeve_ue.py`. Opening the editor, running editor commands and pressing Play all ask for your approval.

- Blender to Unreal in one step: ask her to make something and put it in the level ("make a wooden signpost and put it by the start"). She writes the Blender script, and one approval builds it in Blender, exports it to `outputs\models\<name>.glb`, imports it as one piece, stands it on the ground, saves the level and checks a picture of it rendered in Unreal (`outputs\models\<name>-in-level.png`).
- `editor_gpu_layers` (default 20): while Unreal Editor is open, Maeve keeps only this many of her model's 40 layers on the graphics card so the two fit in 16 GB. Without it the editor crashed with a GPU error on this PC. She answers at about 29 words a second instead of 95 while the editor is open, and goes back to full speed on her next reply after it closes. Raise it (30 is about 49 a second) if Unreal stays stable; lower it if Unreal reports GPU crashes.

## 3D view

View, then Open 3D view (or ask Maeve to show you a model) opens her 3D companion in its own window. While it's open she shows when she is thinking, working and talking, and greets you when a reply is done. Her `show_model` tool loads any .glb she made onto a turntable beside her and lets her see it, so she can check and talk about her own game art.

## Skills that came from the old tabs

The Coding, Photos & Video and Bible Study tabs are gone; their guidance now lives in `skills/coding`, `skills/photos-and-video` and `skills/bible-study`, word for word. Maeve loads one when a task fits. Edit or delete them like any other skill.

## addons/

One file per LoRA add-on that Maeve installed (Studio Pictures "Add a LoRA" drop box, or chat: `/lora add <file> as toggle|slider|style at 1.0 name X`, or just "install the X LoRA as a yes/no at 1.0"). `mode` toggle = Yes/No at one fixed strength, slider = Yes/No with a strength slider. `/lora` lists them, `/lora remove <name>` takes one off (its settings file moves to backups/removed-addons; the LoRA file stays installed). Works offline.
