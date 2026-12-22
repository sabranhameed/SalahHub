# Salah Hub

Adhan, prayer reminders and Quran on your HomePod, run from your Mac mini and controlled from your iPhone. There's no Alexa and no cloud service. Prayer times are worked out on the Mac itself.

## What it does

- **Adhan at all five prayers** on your HomePod, with a separate (softer) Fajr adhan.
- **A reminder chime** a set number of minutes before each prayer (10 by default).
- **Scheduled Quran**, for example Surah Al-Kahf on Friday mornings. It can play a file or an Apple Music playlist.
- **An iPhone control page** that shows today's times and a countdown. From it you can turn the adhan on or off for each prayer, set the volumes, test the adhan, stop playback, pause for 3 hours, play Quran, and see the week ahead.
- **Akram Jomaa's own prayer times**, downloaded automatically twice a day, with iqama times shown. Times are estimated when the masjid's own times aren't available yet.

## Install (on the Mac mini, about 5 minutes)

1. Copy the `SalahHub` folder to the Mac mini, for example by AirDrop, and open **Terminal**.
2. Run:
   ```
   cd ~/Downloads/SalahHub
   chmod +x install.sh
   ./install.sh
   ```
   If macOS asks to install the **Command Line Tools**, click Install. Run `./install.sh` again when it finishes.
3. When macOS asks whether **python3** (or caffeinate) may control **Music**, click **OK**. If the firewall asks about incoming connections, click **Allow**.
4. The installer prints an address like `http://Your-Mac-mini.local:8787` and a 4-digit **PIN**. Open that address in Safari on your iPhone (on the same Wi-Fi), enter the PIN, then tap **Share → Add to Home Screen**.
5. On the iPhone page, go to **Speaker & volume** and turn on each HomePod or AirPlay speaker that should play. If you turn on more than one, they play at the same time.

Salah Hub then runs in the background and starts by itself whenever the Mac mini starts. It also keeps the Mac from going to sleep when idle.

**Keep the Mac mini ready:** in System Settings → Energy, turn on *Prevent automatic sleeping when the display is off* and *Start up automatically after a power failure*. In System Settings → Users & Groups, turn on automatic login. Salah Hub only runs while your account is logged in. If FileVault is on, automatic login isn't available, so after a restart log in once by hand.

## Wake before prayers

If the Mac mini is put to sleep, Salah Hub wakes it about 3 minutes before each adhan, reminder and scheduled recitation. It uses macOS's built-in `pmset` wake schedule and plans about a day and a half ahead. When the masjid's times or your settings change, it updates the schedule.

While installing, `install.sh` asks: **"Let Salah Hub wake this Mac before prayers?"** Answer **Y** and type your Mac password once. That adds one rule (`/etc/sudoers.d/salahhub`) that lets Salah Hub run only `pmset schedule wake` and `pmset schedule cancel wake`, nothing else. You can turn waking on or off on the iPhone page under **Mac mini**. The page also shows the next scheduled wake.

To see the wakes macOS has scheduled, run `pmset -g sched` in Terminal.

A sleeping Mac can wake itself. A Mac that is shut down or has lost power can't. Also turn on **Start up automatically after a power failure** and automatic login (see below).

## Add your audio

Put your audio files in `~/SalahHub/media`:

| File | Used for |
|---|---|
| `adhan.mp3` | Dhuhr, Asr, Maghrib, Isha |
| `adhan_fajr.mp3` | Fajr (optional; the regular adhan plays if it's missing) |
| `chime.wav` | Reminder before prayer (included) |
| `quran/…` | Any recitations, e.g. `quran/18-al-kahf.mp3` |

Until you add `adhan.mp3`, the chime plays at prayer times so you can still check everything works. Files you play are added to a playlist named **Salah Hub** in the Music app.

## Akram Jomaa's own times (downloaded automatically)

Twice a day, Salah Hub downloads Akram Jomaa Islamic Center's published adhan and iqama times from its page on the Pillars app:
https://thepillarsapp.com/mosques/ca/calgary/akram-jomaa-islamic-center/

- Every day it downloads is saved in `timetable.csv` and kept, even after it drops off that page.
- The iPhone page shows the iqama time under each prayer.
- If the download fails (no internet, or the page changes), Salah Hub keeps using the days it already has. After those run out, it **estimates** times the way the masjid's winter timetable works: Fajr 90 minutes before sunrise, Isha 90 minutes after Maghrib, Dhuhr and Asr calculated. In December 2026 these estimates matched the masjid to within a minute. They may drift in summer, so check the **Masjid times** section now and then. It shows when the last download happened and how far ahead the times go.
- You can tap **Update masjid times now** to download straight away, or turn automatic downloads off.

The adhan plays at the masjid's **adhan** time, not at iqama.

If you ever have the masjid's full timetable instead, you can save it as `~/SalahHub/timetable.csv` with the same columns as `timetable.example.csv`.

## Useful commands (Terminal on the Mac mini)

```
# restart (after editing config.json or adding timetable.csv)
launchctl kickstart -k gui/$(id -u)/local.salahhub

# see what it's been doing
tail -n 50 ~/SalahHub/logs/salahhub.log

# remove it from startup, cancel its wakes and remove its wake permission (keeps your files)
~/SalahHub/uninstall.sh
```

## Settings file

Most settings can be changed from the iPhone page. A few are only in `~/SalahHub/config.json`:

- `method` (for estimated days only): `fixed90` (default, matches the masjid's winter pattern), `isna`, `mwl`, `karachi`, `makkah`, `egypt` or `fcna13`
- `masjid_sync`: `enabled`, `url` and `every_hours` for the masjid download
- `asr`: `standard` or `hanafi`
- `high_lat`: how Fajr and Isha are handled in Calgary's summer: `angle_based` (default), `one_seventh`, `middle_of_night` or `none`
- `wake`: `enabled` and `lead_minutes` (how many minutes before each event to wake the Mac; default 3)
- `pin`: the iPhone page PIN. Set it to `""` to turn the PIN off.
- `port`: the web page port (default 8787)

## Privacy

Everything runs on your Mac mini and your home Wi-Fi. The only thing it fetches from the internet is the masjid's public timetable page, twice a day. No account is needed, and nothing about you is sent. The iPhone page only works on your home network and is protected by the PIN. Audio goes to the HomePod over AirPlay through Apple's Music app.

## Troubleshooting

- **Nothing plays:** check System Settings → Privacy & Security → Automation and make sure python3 (or caffeinate) is allowed to control Music. Then press **Test adhan**.
- **"Speaker not found":** open the Music app on the Mac mini, click the AirPlay button, and confirm the speaker appears there. Then tap **Refresh** under Speaker & volume on the iPhone page. A stereo pair of HomePods shows up as one speaker.
- **"Not allowed to schedule wakes yet":** run `./install.sh` again and answer Y to wake before prayers.
- **The iPhone page won't open:** make sure the iPhone is on the same Wi-Fi, and try the Mac's IP address instead (System Settings → Wi-Fi → Details), e.g. `http://192.168.1.20:8787`.
