# Depth Pro 2-S shadow (Mac, read-only)

A parallel, watch-only depth view next to the existing Depth Anything setup. It does not feed explorer, steering, safety or Home Assistant, and it makes no motion calls. Frames stay in memory on the Mac. The CSV is numbers only; it does not save pictures.

Uses Apple Depth Pro 2 size S (97 MB) in a separate venv at `~/depthpro2-venv`. License is research / non-commercial only, which is fine for this home test.

## Start and stop

On the Mac, after `~/src/meccanoid-brain` is up to date:

```bash
~/src/meccanoid-brain/scripts/mac/depthpro2.sh start          # head cam, default
~/src/meccanoid-brain/scripts/mac/depthpro2.sh start --cam floor
~/src/meccanoid-brain/scripts/mac/depthpro2.sh status
~/src/meccanoid-brain/scripts/mac/depthpro2.sh stop
```

If the Pi cameras are off, smoke-test with a still or the Mac camera (still read-only; no frames are saved):

```bash
~/src/meccanoid-brain/scripts/mac/depthpro2.sh start --image /path/to/room.jpg
~/src/meccanoid-brain/scripts/mac/depthpro2.sh start --webcam 0
```

Not installed as a login item. It stays off until you start it. Log: `~/depthpro2-shadow.log`. CSV: `~/depthpro2-shadow.csv`.

## URLs (Mac, LAN)

| What | URL |
| --- | --- |
| JSON: fps, latency, frame age, left/center/right bottom-third median meters | http://127.0.0.1:8791/status |
| Color depth still (red near, blue far, zone labels) | http://127.0.0.1:8791/depth.jpg |
| Color depth stream | http://127.0.0.1:8791/depth.mjpg |

The existing depth / floor hint stays on http://127.0.0.1:8790/floor_hint and its floor view. Open both side by side.

From another computer on the LAN, use the Mac's address (`<mac-ip>`) in place of `127.0.0.1`.

## Compare with a tape tomorrow

1. Start the shadow. Confirm `/status` shows `"ok": true` and a steady fps.
2. Park Mecca facing something you can measure (wall, couch front, chair leg). Do not drive for this check unless you have already approved a motion test.
3. Measure left, center and right in the bottom third of the head cam (or the floor cam if you started with `--cam floor`), tape on the floor to the object, in meters.
4. Read `zones_m` from `/status` or the numbers on `/depth.jpg`. Write the tape vs reported meters. A consistent scale error (everything 10% long or short) is usually focal-length estimate error, not a bust.
5. Optional: `~/depthpro2-shadow.csv` already logs Depth Pro 2 meters next to the current `/floor_hint` words and `near_cm`, when that service is up.
6. Stop it when you are done so it is not sitting on the Mac overnight.

Env if you need them: `DEPTHPRO2_PORT` (default 8791), `DEPTHPRO2_HZ` (default 3), `DEPTHPRO2_MAX_W` (default 854), `DEPTHPRO2_WINDOW` (default 4), `DEPTHPRO2_CAM`, `DEPTHPRO2_CSV`.
