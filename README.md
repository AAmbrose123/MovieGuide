# Movie Guide

A visual guide to the movies and shows in your folders: posters, IMDb / Rotten Tomatoes / Metacritic scores, cast and plot, plus libraries, playlists, pins and your own ratings.

## Download
Get **MovieGuide.exe** from the [latest release](https://github.com/AAmbrose123/MovieGuide/releases/latest) and run it. Nothing to install. Your settings and cache live in `%APPDATA%\MovieGuide`.

The app checks for new versions on startup and every few hours. When there is one, it shows a prompt in the bottom-right corner; **Update now** downloads it and restarts the app.

Optional files next to the exe:
- `matches.json`: hand-picked matches, `{"<file or folder path>": "tt1234567"}`
- `custom posters\tt1234567.jpg`: your own poster for a title

## Sync directly from a PC

Use Movie Guide 3.15.0 or later on each PC on the same local network. In **Settings → PCs & sync**, enable **Nearby playback** on the receiving PCs. Open a local movie or show on the source PC and click **Sync with other PC**. Enable nearby playback if prompted. Click **Pair** beside a new PC and choose **Allow** on that PC once. No phone or Tailscale connection is required.

Choose the PCs, select a season and episode for shows, and click **Play on … PCs**. For movies, the selected copy is used. The source controls playback. Reopen the picker to stop sync. To wake a paired PC, first refresh the picker while that PC is awake. Wake-on-LAN and the Movie Guide launcher must be available if the PC is asleep and the app is closed.

## Choose a destination on a title

On the phone, open a movie or show and choose the named PC, this device or **Sync PCs** under **Where to watch**. The phone remembers this choice. In Sync PCs mode, tap **Choose PCs & play** for a movie or tap an episode. Select the other PCs, then tap **Play on … PCs** or **Wake & play**. The source PC is included automatically.

## Wake and sync

With version 3.13.0 or later on both PCs, connect the phone to the awake source PC. Open **Sync PCs** and refresh once while the receiving PCs are awake and paired. The source stores their signed adapter details locally for this phone. When a PC stops responding, select it and tap **Wake & sync**. The source sends a Wake-on-LAN packet on the local network and waits up to 75 seconds for a trusted response before joining playback. An offline PC may also be disconnected or powered off.

Enable Wake-on-LAN on each receiver and leave Movie Guide open or enable its phone launcher. Ethernet is recommended. Wireless adapters need wireless wake support. This feature does not unlock Windows or change firmware or power settings.

## Sync PCs from your phone over Wi-Fi

Install Movie Guide 3.12.0 or later on each PC. Enable **Settings → Phone remote** and approve the same phone once on each PC, unless it is already trusted. Keep the PCs awake on the same private network. Leave Movie Guide open or enable **Let my phone start Movie Guide when it's closed**.

1. Connect the phone remote to the PC with the movie or show.
2. Tap the PC name or open **Playing**, then tap **Sync PCs**.
3. Select the other PCs and confirm. Start a title on the source PC within two minutes, or add PCs during playback.
4. Use the phone to pause, resume or seek. Reopen **Sync PCs** to change the group or **Stop sync** to continue on the source alone.

Only the source PC needs the video. No Tailscale setup is required on the local network. If a PC is missing, check that Windows allows Movie Guide on private networks and that Wi-Fi client isolation is off. Guest networks often prevent devices from seeing each other.


## Send playback and watch in sync

Use Movie Guide 3.11.0 or later on each PC. Turn on **Settings → Phone remote** on the home PC and start a library movie or episode there. Leave Movie Guide open while streaming.

- **Move playback** — Open the paired remote on your phone or browser, or connect another Windows PC using the steps below. Choose **Send playback** on the home PC, select the device and accept there. The source pauses when the new player starts. You can also choose **Continue on this device** from the phone’s playback controls.
- **Watch together** — Select **Join in sync** on each connected Windows PC. Use the home PC or its phone remote to pause, resume and seek for everyone. Close a follower’s player to leave. Network buffering can briefly separate the players.
- **Choose where to play** — Tap the connected PC name on the phone to change libraries. On a movie or show, choose the named PC or this device before pressing Play or selecting an episode.

The built-in player handles library videos when VLC is unavailable and the home window is open. For original-quality streams that require audio conversion, seeking switches to up to 1080p so audio and video start together.


## Remote PC

With Movie Guide 3.8.0 on the traveling PC, your home library opens in the usual Movies, Shows and Playlists tabs. Playback stays in the same window. A home PC running 3.7.0 works too.

1. Connect both PCs to the same Tailscale network. Keep the home PC awake with Movie Guide running and Phone remote enabled. Check **Settings → Phone remote → Away from home** for its address and firewall status.
2. On the traveling PC, select **Settings → Remote PC → Connect to home PC** and enter the home PC’s Tailscale IPv4 address. Append the port if different from 47800.
3. Approve this Windows PC at home. The desktop connection has its own pairing, even if you used the previous phone-style window. Test from a different network before leaving home.
4. Select a title and press **Play**. Movie Guide checks for FFmpeg on startup and installs it in its own Windows app data folder if missing (about 200 MB once per Windows user). Choose **Original** on Android to keep the original picture while converting incompatible audio to stereo AAC. If setup fails, reconnect to the internet and reopen Movie Guide.

Use **Home PC → Use this PC** to return to your local folders and turn off automatic reconnection. Remote playlists are read-only. The home PC manages files and cover art.

### Watch without internet

In 3.10.0 or later, connect to your home library first. Choose **Download** beside a movie or the down arrow on an episode. Downloads use the original file size. Leave Movie Guide running until the item says **Ready offline**. Open **Downloads** and test playback before traveling, since the local player needs to support the original format. External text subtitle files are saved when available.

On the road, use the down arrow in the top toolbar or **Open Downloads** on the connection screen. Select **Play** on a saved copy. No connection to the home PC is required. **Remove** only deletes the local download. The normal Play button in the home library still streams.

### Playback controls

In version 3.9.0, move the pointer to reveal the controls. Use Space to play or pause, Left and Right to jump ten seconds, Up and Down for volume, M to mute, F for full screen, C for subtitles, N for the next episode and Esc to go back. The player offers Fit, Fill and Stretch, playback speed and a timeline with a time preview. Additional audio tracks and lower streaming resolutions require FFmpeg on the home PC.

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
