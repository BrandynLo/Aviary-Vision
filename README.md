# Aviary Bird Monitor

I built Aviary to see what visits my bird feeder while I'm away. A Raspberry Pi 5 starts recording when a motion sensor goes high and the camera sees movement in the part of the frame I'm watching. While a clip is recording, the Hailo accelerator looks for birds. I can open the recordings on my home network and jump to the point where the model saw one.

![Aviary Bird Monitor playing an indoor bench-test clip in its local dashboard](docs/images/dashboard-playback.png)

*An early indoor test clip. It showed that the motion trigger, MP4 recording, and browser playback worked together.*

## How it works

```mermaid
flowchart TD
    PIR["Mini PIR"] --> Recorder["Python recorder"]
    Camera["NoIR camera"] -->|OpenCV motion mask| Recorder
    Recorder -->|Sampled frames| Hailo["Hailo-10H / YOLOv8m"]
    Hailo -->|Bird boxes and confidence| Recorder
    Recorder -->|FFmpeg H.264| Clips["MP4 clips"]
    Recorder --> Index["SQLite index"]
    Clips --> Dashboard["Flask dashboard"]
    Index --> Dashboard
```

The PIR detects motion in front of the sensor. OpenCV checks for enough movement inside a configurable mask in the camera image. Both checks have to pass before a clip starts. Here's the condition from [`monitor.py`](monitor.py):

```python
visual_motion = motion.update(frame)
triggered = now >= warm_until and pir.is_active and visual_motion
```

Once recording starts, the Hailo-10H runs YOLOv8m on sampled frames. The recorder keeps detections labeled **bird** with confidence of at least **45%** by default. It links each box, confidence score, observation time, and playback offset to the clip in SQLite. A motion clip can still appear under **All recordings** with zero detections. The model uses a single bird class, so the dashboard can show where it saw a bird but can't identify the species.

Clips and detections stay on the Pi. The Flask dashboard reads the local archive and draws boxes in the browser during playback.

## Hardware

| Part | What I used it for |
| --- | --- |
| Raspberry Pi 5 (8 GB), Active Cooler, microSD card, and 27 W USB-C supply | Run the recorder and dashboard. |
| Raspberry Pi Camera Module 3 Wide NoIR and a Pi 5 camera cable | Capture the feeder, with infrared illumination for night use. |
| Raspberry Pi AI HAT+ 2 (Hailo-10H) | Run YOLOv8m inference on the Pi. |
| Three-pin mini PIR, breadboard, and jumper wires | Confirm motion in front of the camera. |
| Separate 850 nm IR illuminator and its matching power supply | Light the scene for after-dark testing. |

![Aviary's Raspberry Pi 5 beside the Camera Module 3 Wide NoIR, with the Active Cooler installed](docs/images/pi-camera-and-cooler.png)

### Wire the PIR

Shut down the Pi and disconnect power before wiring. Use the terminal markings on your PIR module to identify power, output, and ground. The table matches the wiring in my bench notes.

| Mini PIR terminal | Physical Pi pin | Function |
| --- | --- | --- |
| `+` | **17** | 3.3 V power |
| `O` | **11** | Signal on BCM GPIO17 |
| `−` | **6** | Ground |

![Pi 5 GPIO header diagram mapping physical pin 17 to PIR power, pin 11 to signal, and pin 6 to ground](docs/images/pi5-pir-wiring.png)

Physical pin **17** and **BCM GPIO17** are different pins. Physical pin 17 powers the sensor, while BCM GPIO17 is the signal on physical pin 11. You can use physical pin **1** as another 3.3 V power connection for the PIR. The signal still goes to pin 11.

![The mini PIR on a breadboard next to the Pi 5 and AI HAT+ 2 during the bench setup](docs/images/pir-bench-setup.png)

Install the Active Cooler, connect the camera to a CAM/DISP connector with the Pi 5 camera cable, and fit the AI HAT+ 2 with its PCIe ribbon and spacers. Check that you can still reach the required GPIO pins with the HAT installed.

[Raspberry Pi GPIO pinout](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio) · [Camera installation](https://www.raspberrypi.com/documentation/accessories/camera.html) · [AI HAT installation](https://www.raspberrypi.com/documentation/accessories/ai-hat-plus.html) · [Mini PIR pin markings](https://www.pishop.us/product/breadboard-friendly-mini-pir-motion-sensor-with-3-pin-header/)

## Set up the Pi

If your Pi already runs **Raspberry Pi OS (64-bit), Trixie** and accepts SSH connections, go straight to the software install.

<details>
<summary>Starting from a fresh microSD card</summary>

In Raspberry Pi Imager, select **Raspberry Pi 5** and **Raspberry Pi OS (64-bit)**. Choose your microSD card. Writing the image erases the selected card, so check the drive before continuing. In the customisation screens, set a hostname, create a user, configure Wi-Fi if needed, and enable SSH. I named mine `Aviary`.

![Raspberry Pi Imager confirming a successful 64-bit Raspberry Pi OS write with SSH enabled](docs/images/pi-imager-complete.png)

Insert the card and boot the Pi. Connect from your workstation using your Pi username and hostname. Use the Pi's IP address if the `.local` name doesn't resolve.

```powershell
ssh YOUR_PI_USER@aviary.local
```

[Raspberry Pi Imager and headless setup](https://www.raspberrypi.com/documentation/computers/getting-started.html)

</details>

### Install the camera and Hailo software

On the Pi, update Raspberry Pi OS and reboot.

```bash
sudo apt update
sudo apt full-upgrade
sudo reboot
```

Reconnect over SSH. Install the Hailo-10H packages and app dependencies, then reboot again.

```bash
sudo apt install dkms hailo-h10-all hailo-models rpicam-apps \
  python3-picamera2 python3-opencv python3-gpiozero python3-lgpio \
  python3-flask python3-waitress ffmpeg
sudo reboot
```

After reconnecting, check that the Hailo identifies as `HAILO10H`, the camera appears as `imx708_wide_noir`, and the app's model file is readable.

```bash
hailortcli fw-control identify
rpicam-hello --list-cameras
test -r /usr/share/hailo-models/yolov8m_h10.hef && echo "YOLOv8m model found"
```

![HailoRT identifying Aviary's accelerator as HAILO10H](docs/images/hailo-device-check.png)

I also ran Raspberry Pi's camera-and-Hailo demo before starting Aviary. Run it with the recorder stopped so the two processes aren't competing for the camera.

```bash
rpicam-hello -n -t 5000 \
  --post-process-file /usr/share/rpi-camera-assets/hailo_yolov8_inference.json
```

[Raspberry Pi AI software guide](https://www.raspberrypi.com/documentation/computers/ai.html)

## Record and play a test clip

For a fresh install, extract the project bundle on your workstation. From the parent of the extracted `bird-monitor` folder, copy it to the Pi. Replace the example SSH target with yours.

```powershell
$Pi = 'YOUR_PI_USER@aviary.local'
scp -r .\bird-monitor "${Pi}:~/"
```

On the Pi, open two SSH sessions. Start the recorder in the first one.

```bash
cd ~/bird-monitor
/usr/bin/python3 monitor.py
```

Start the dashboard in the other session.

```bash
cd ~/bird-monitor
/usr/bin/python3 -m waitress --listen=0.0.0.0:8080 --call dashboard:create_app
```

Both commands use the `data/` directory under the project when started this way. On a device on the same network, open `http://aviary.local:8080/` or substitute the Pi's IP address. The dashboard has no login, so keep it on a trusted local network.

1. After starting the recorder, let the PIR settle for **60 seconds**.
2. Walk through both the PIR's field of view and the part of the image the recorder is watching.
3. Wait for `Saved …` in the recorder log. Open **All recordings**, click the newest UTC timestamp, and play the clip.
4. When you have footage with a bird detection, open **Bird detections**. Click a detection time to jump to it in the player.

![Aviary's recordings list showing the length and detection count for indoor test clips](docs/images/dashboard-recordings.png)

*These test clips confirmed recording and playback. The zero counts are expected for the indoor test scene.*

## Tune the feeder view

By default, OpenCV watches the whole frame. If branches or background traffic keep triggering clips, edit `motion_regions` in [`config.json`](config.json) and restart the recorder. The coordinates are fractions of the image width and height from the top-left. Set the existing `motion_regions` property to the value shown below to watch a rectangle in the middle and lower part of the image.

```json
{
  "motion_regions": [[[0.20, 0.30], [0.80, 0.30], [0.80, 0.85], [0.20, 0.85]]]
}
```

| Setting | Default | What it controls |
| --- | --- | --- |
| `motion_threshold` | `0.003` | Fraction of the masked image that must visibly change. |
| `pixel_threshold` | `20` | Minimum brightness difference used to identify changed pixels. |
| `motion_frames` | `2` | Consecutive frames that must pass the OpenCV check. |
| `tail_seconds` / `max_clip_seconds` | 5 s / 30 s | Stop after 5 s without combined motion, or at 30 s. |
| `width`, `height`, `fps` | 1280 × 720 at 15 fps | Default H.264 clip size and frame rate. |
| `inference_seconds` / `bird_confidence` | 0.5 s / 0.45 | How often to sample frames and the minimum stored confidence. |

The mask controls what can start or extend a clip. The model still sees the full recorded frame. A small bird can be hard for the PIR or the model to pick up in a wide view, so check actual visits before locking in the camera angle.

For an after-dark test, power the IR illuminator separately and aim it at the feeder. If the camera is behind a clear cover, play a clip and check for glare from the lamp. Test the PIR in its final position too. A window in front of the PIR can reduce its ability to see motion.

## Start automatically after boot

Stop the two foreground commands with **Ctrl+C** before starting the services. The included units expect the project at `~/bird-monitor`.

```bash
cd ~/bird-monitor
mkdir -p ~/.config/systemd/user
cp services/*.service ~/.config/systemd/user/
systemctl --user daemon-reload
sudo loginctl enable-linger "$(id -un)"
systemctl --user enable --now bird-monitor.service bird-dashboard.service

systemctl --user status bird-monitor.service bird-dashboard.service
journalctl --user -u bird-monitor.service -u bird-dashboard.service -f
```

## Where clips go and when they get deleted

The recorder writes MP4s to `data/clips/` and stores clip details and detections in `data/events.sqlite3`. Keep this directory out of Git.

| Cleanup rule | Default |
| --- | --- |
| Clip age | Delete indexed clips older than **14 days**. |
| Archive size | Prune oldest indexed clips when the MP4 archive exceeds **8 GiB**. |
| Available disk space | Prune oldest indexed clips when less than **2 GiB** is free. |

Cleanup runs on recorder startup, after a clip finishes, and about once a minute while idle. Deleting an indexed clip through cleanup also removes its detection rows. Copy any footage you want to keep to a folder outside the archive.

## Troubleshooting

- **The PIR never triggers.** Stop the recorder, run `watch -n 0.5 pinctrl get 17`, and move past the sensor after it has warmed up. Look for `hi` and `lo`. If it stays low, check the pin numbers, the sensor labels, and the breadboard connections.
- **The PIR changes state but nothing saves.** Check that the camera sees movement inside the configured mask and that there is space under both storage limits. Look at the recorder log for FFmpeg, camera, or Hailo errors.
- **The camera or Hailo fails to open.** Run the individual hardware checks above and make sure another camera process is stopped. This build expects the Hailo-10H model at `/usr/share/hailo-models/yolov8m_h10.hef`.
- **Clips play, but Bird detections is empty.** Review **All recordings** first. A clip can record correctly even when its sampled frames contain no bird above the configured confidence.

## Where the code lives

| File | What it does |
| --- | --- |
| [`monitor.py`](monitor.py) | Reads the PIR and camera, checks motion, runs inference, and feeds frames to FFmpeg. |
| [`config.json`](config.json) | Holds the GPIO, motion, inference, and storage settings. |
| [`archive.py`](archive.py) | Writes the clip index, stores detections, and handles archive cleanup. |
| [`dashboard.py`](dashboard.py) | Serves recording pages and MP4 files through Flask. |
| [`templates/`](templates/) and [`static/player.js`](static/player.js) | Render the recordings and draw bird boxes during playback. |
| [`services/`](services/) | Starts the recorder and dashboard through systemd. |

## Nighttime IR Camera Test

I tested the Camera Module 3 Wide NoIR after dark. With the IR illuminator aimed directly at the feeder, the image lost detail in the brightest areas. I adjusted the light while watching a live preview until the feeder openings and perch were visible.

| Before adjustment | After adjustment |
| :---: | :---: |
| <img width="97" height="138" alt="image" src="https://github.com/user-attachments/assets/21891bba-3369-4398-a5a6-757ec84dce6a" /> | <img width="146" height="189" alt="image" src="https://github.com/user-attachments/assets/17bd4d18-40aa-4a86-88f6-a0d6f24c8bed" /> |
### Reproduce the test

**1. Start the live preview on the Pi.** SSH into Aviary and stop Bird Monitor to free the camera.

```bash
systemctl --user stop bird-monitor.service
rpicam-vid -n -t 0 --width 1280 --height 720 --framerate 15 \
  --codec libav --libav-format mpegts -o 'tcp://0.0.0.0:8888?listen=1'
```

**2. Adjust the light while watching VLC.** On Windows, select **Media → Open Network Stream** and enter `tcp://aviary.local:8888`. Aim the illuminator until you can see detail around the feeder and perch.

**3. Capture a still and resume recording.** Press **Ctrl+C** in the SSH session to stop the preview, then run these commands on the Pi.

```bash
rpicam-still -n -t 3000 -o ~/ir-night-test.jpg
systemctl --user start bird-monitor.service
```

**4. Copy the photo to Windows.** Run this in a local PowerShell window.

```powershell
scp brandyn@aviary.local:ir-night-test.jpg .
```

**Configure online:**
```powershell
brandyn@Aviary:~ $ systemctl --user start bird-monitor.service
brandyn@Aviary:~ $ systemctl --user show bird-monitor.service -p ActiveState -p SubState -p NRestarts
```
