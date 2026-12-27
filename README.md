# Movie Guide

A visual guide to the movies and shows in your folders: posters, IMDb / Rotten Tomatoes / Metacritic scores, cast and plot, plus libraries, playlists, pins and your own ratings.

## Download
Get **MovieGuide.exe** from the [latest release](https://github.com/AAmbrose123/MovieGuide/releases/latest) and run it. Nothing to install. Your settings and cache live in `%APPDATA%\MovieGuide`.

The app checks for new versions on startup and every few hours. When there is one, it shows a prompt in the bottom-right corner; **Update now** downloads it and restarts the app.

Optional files next to the exe:
- `matches.json`: hand-picked matches, `{"<file or folder path>": "tt1234567"}`
- `custom posters\tt1234567.jpg`: your own poster for a title

## Remote PC

Remote PC mode lets you watch your home library on another Windows PC inside Movie Guide. Build the app from this branch to use the feature before its next release.

1. Connect both PCs to the same Tailscale network. Keep the home PC awake with Movie Guide running.
2. On the home PC, enable **Settings → Phone remote**. Check **Away from home** for the Tailscale address and firewall status.
3. On the second PC, open **Settings → Remote PC → Connect to home PC**. Enter the home PC’s Tailscale IPv4 address. If Movie Guide shows a port other than 47800, append the port to the address.
4. Approve the pairing on the home PC before you leave. Select a movie and choose **Watch here**. Test from a different network, such as a mobile hotspot.

The app remembers the address and pairing on the second PC. Use **Connection → Disconnect / change PC** to return to the connection screen. To open directly in Remote PC mode, run `MovieGuide.exe --remote-pc` or name a copy `MovieGuide Remote.exe`.

## Alexa
"Alexa, ask Movie Guide to play Alien." Switch it on under Settings > Alexa, which also lists the one-time steps on Amazon's side (a free, private skill on your own account).

How it works: Amazon calls this PC's Tailscale Funnel address (`/alexa` only), the background helper checks the request is signed by Amazon for your skill, then hands it to Movie Guide, opening it first if it's closed. Code: `mg_alexa.py` and the Alexa part of `movie_guide.py`. Tests: `python -m unittest tests.test_alexa`.

## Publishing an update
1. Make your changes to `movie_guide.py` / `guide_ui.html`.
2. Double-click **release.bat**, then enter a new version number and a one-line note.
3. GitHub Actions builds `MovieGuide.exe` and publishes it as a release (about 3–5 min).

You can also create a release on github.com (tag like `v1.2.0`), and the build attaches the exe to it.

## Running from source
`Movie Guide.bat` (needs Python; installs pywebview on first run). `build_exe.bat` builds the exe locally for testing.
