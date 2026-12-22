# Salah Hub

Adhan, prayer reminders and Quran on your HomePod, run from your Mac mini and controlled from your iPhone. There's no Alexa and no cloud service. Prayer times are worked out on the Mac itself.

## What it does

- **Adhan at all five prayers** on your HomePod, with a separate (softer) Fajr adhan.
- **A reminder chime** a set number of minutes before each prayer (10 by default).
- **Scheduled Quran**, for example Surah Al-Kahf on Friday mornings. It can play a file or an Apple Music playlist.
- **An iPhone control page** that shows today's times and a countdown. From it you can turn the adhan on or off for each prayer, set the volumes, test the adhan, stop playback, pause for 3 hours, play Quran, and see the week ahead.
- **Your masjid's own prayer times or your city's**: pick your masjid (about 1,800 in the US, UK and Canada) and its published adhan and iqama times are downloaded twice a day. Anywhere else in the world, pick your city and times are calculated, or upload your masjid's timetable.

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
5. On the iPhone page, **choose your masjid or your city** (see below).
6. Go to **Speaker & volume** and turn on each HomePod or AirPlay speaker that should play. If you turn on more than one, they play at the same time.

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

## Choose your masjid or city

The first time you open the iPhone page, it asks where prayer times should come from. You can change it any time under **Prayer times → Change**.

- **My masjid:** search by masjid name or city and tap **Choose**. Salah Hub gets that masjid's own published adhan and iqama times from its page on the Pillars app (thepillarsapp.com) and checks for new days twice a day. Every day it downloads is kept, even after it drops off that page. The directory covers about 1,800 masjids in the US, UK and Canada.
- **My city:** for anywhere in the world. Search for your city and Salah Hub calculates the times on the Mac. It picks the calculation method usually used in that country, for example ISNA in North America, Muslim World League in the UK, Karachi with Hanafi Asr in Pakistan, or Umm al-Qura in Saudi Arabia. You can change the method and Asr, and add or subtract minutes for each prayer to match your masjid. City search uses Open-Meteo's free place search.
- **Own timetable:** first choose your city (for the time zone), then upload your masjid's timetable as a CSV file from your iPhone. Use the same columns as `timetable.example.csv`: `date,fajr,sunrise,dhuhr,asr,maghrib,isha`, with dates like `2027-01-31` and times like `05:42` or `5:42 PM`. You can also add `fajr_iqama`, `dhuhr_iqama` and so on to show iqama times.

**Days the timetable doesn't cover yet** are estimated. With a masjid or your own timetable, Salah Hub compares the published times with every calculation method and both Asr times, and uses whichever matches best, with small corrections for each prayer. In testing, the estimates matched masjids in Calgary, London, New York and Maryland to within about 1.5 minutes. The iPhone page shows which settings it chose and how closely they match.

The adhan plays at the **adhan** time, not at iqama.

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

- `source`, `masjid` and `location`: set by the iPhone page when you choose your masjid or city
- `method`: `isna`, `mwl`, `egypt`, `karachi`, `makkah`, `dubai`, `kuwait`, `qatar`, `singapore`, `turkey`, `france`, `russia`, `fcna13` or `fixed90` (Fajr and Isha 90 minutes from sunrise and sunset)
- `auto_tune`: match the estimates to your masjid's timetable (default on)
- `masjid_sync`: `enabled` and `every_hours` for the masjid download
- `asr`: `standard` or `hanafi`
- `high_lat`: how Fajr and Isha are handled at high latitudes in summer: `angle_based` (default), `one_seventh`, `middle_of_night` or `none`
- `wake`: `enabled` and `lead_minutes` (how many minutes before each event to wake the Mac; default 3)
- `pin`: the iPhone page PIN. Set it to `""` to turn the PIN off.
- `port`: the web page port (default 8787)

## Privacy

Everything runs on your Mac mini and your home Wi-Fi. It only goes online to download your masjid's public timetable page (twice a day), to look up places and time zones when you search during setup, and to fetch the public masjid directory once a week. No account is needed, and nothing about you is sent. The iPhone page only works on your home network and is protected by the PIN. Audio goes to the HomePod over AirPlay through Apple's Music app.

## Troubleshooting

- **Nothing plays:** check System Settings → Privacy & Security → Automation and make sure python3 (or caffeinate) is allowed to control Music. Then press **Test adhan**.
- **"Speaker not found":** open the Music app on the Mac mini, click the AirPlay button, and confirm the speaker appears there. Then tap **Refresh** under Speaker & volume on the iPhone page. A stereo pair of HomePods shows up as one speaker.
- **"Not allowed to schedule wakes yet":** run `./install.sh` again and answer Y to wake before prayers.
- **The iPhone page won't open:** make sure the iPhone is on the same Wi-Fi, and try the Mac's IP address instead (System Settings → Wi-Fi → Details), e.g. `http://192.168.1.20:8787`.
