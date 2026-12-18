# Thermal guard

`ops/thermal-guard` is a root systemd service that keeps the desktop's CPU and GPU from
staying hot. It is a property of the machine, not of the app: Lunaschal neither starts
it nor depends on it, and auto-deploy does not update it.

| Chip               | Lowers after 30 s at | What it does        | Restores after 5 min below |
| ------------------ | -------------------- | ------------------- | -------------------------- |
| CPU (`k10temp`)    | 80°C                 | turns boost off     | 70°C                       |
| GPU (`nvidia-smi`) | 80°C                 | caps power at 180 W | 70°C                       |

Stopping the service restores whatever it lowered.

## Install, and reinstall after editing

```sh
sudo install -m755 ops/thermal-guard /usr/local/bin/ &&
sudo install -m644 ops/thermal-guard.service /etc/systemd/system/ &&
sudo systemctl daemon-reload &&
sudo systemctl enable thermal-guard &&
sudo systemctl restart thermal-guard
```

## Check it

```sh
systemctl status thermal-guard
journalctl -u thermal-guard     # one line each time it lowers or restores a limit
```

## Temperatures

The desktop has a Ryzen 7 5800X and an RTX 3070.

- **CPU:** the maximum is 90°C. This figure has not been checked against AMD's page.
- **GPU:** NVIDIA lists a
  [93°C maximum](https://www.nvidia.com/en-us/geforce/graphics-cards/30-series/rtx-3070-3070ti/),
  and the card's own target is 83°C.

The 80°C trigger is a judgement call that leaves a margin under both. No published
figure relating temperature to these chips' lifespan was found. If the CPU reaches 80°C
under ordinary load, check the cooler.

With boost off the 5800X runs at about its 3.8 GHz base clock, so games may lose some
frame rate while the limit is on. The switching logic was tested with fake sensors
(`CPU_TEMP`, `BOOST`, `SMI`, `HOT_SECS`, `COOL_SECS` and `STEP` override the real ones).
