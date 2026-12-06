# Wake Word Trainer

Trains custom wake words (microWakeWord for ESPHome and LibreEcho, plus
openWakeWord and NanoWakeWord) from the Home Assistant sidebar.

This app runs [TaterTotterson's microWakeWord trainer](https://github.com/TaterTotterson/microWakeWord-Trainer-Nvidia-Docker)
(the sidebar only adjusts the trainer's links to fit under Home Assistant). It is an independent package and is not affiliated with or
endorsed by Tater.

## No GPU on Home Assistant OS

Home Assistant OS has no NVIDIA driver, so training runs on the CPU. Expect a
full run to take hours. With **Low priority** on (the default), Home Assistant
keeps first claim on the CPU, so start long runs in the evening.

- The first start installs the trainer's Python packages into the app's data
  folder (a few GB, 10 to 20 minutes). The first training run then downloads
  voices and negative datasets (more GB). Make sure the Home Assistant disk
  has room: plan on 30 GB or more.
- Keep **Voices for new words** on `piper`. Qwen and Pocket voices are built
  for a GPU and are very slow here.
- Lower the sample count in the trainer's setup if a run is too slow.

## Echos and satellites

The trainer also listens on port 8789 of Home Assistant's address, without a
login, for clip uploads and model downloads. Point a LibreEcho's wake clip
upload at `http://<home-assistant-ip>:8789`. The JSON links on a word's
**Results & JSON** page use that address too; set **Trainer address** if it
picks the wrong one.
